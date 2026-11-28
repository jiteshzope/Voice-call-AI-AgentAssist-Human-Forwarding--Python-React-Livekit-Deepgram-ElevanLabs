"""Transactional-outbox dispatcher: moves pending outbox rows onto the Celery queue.

    python -m app.workers.dispatcher

Several dispatchers may run at once: `FOR UPDATE SKIP LOCKED` hands each row to exactly one of them.
"""

from __future__ import annotations

import logging
import signal
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import create_sync_engine_for
from app.models.knowledge import Document, DocumentStatus, DocumentVersion, OutboxEvent, OutboxStatus
from app.realtime.channels import publish_business_event_sync
from app.redis_client import make_sync_redis
from app.services.documents import INGEST_EVENT

logger = logging.getLogger("voiceai.dispatcher")

MAX_ATTEMPTS = 10
BATCH_SIZE = 20

Enqueue = Callable[[str], None]
Publish = Callable[[str, dict], None]


def celery_enqueue(version_id: str) -> None:
    from app.workers.celery_app import INGESTION_QUEUE
    from app.workers.ingestion import ingest_document_version

    ingest_document_version.apply_async(args=[version_id], queue=INGESTION_QUEUE)


def backoff_seconds(attempts: int) -> int:
    return min(2**attempts, 600)


def dispatch_once(engine: sa.Engine, enqueue: Enqueue, publish: Publish, batch_size: int = BATCH_SIZE) -> int:
    """Dispatch up to `batch_size` due outbox rows. Returns how many were enqueued."""
    dispatched = 0
    with Session(engine) as session, session.begin():
        events = session.scalars(
            sa.select(OutboxEvent)
            .where(OutboxEvent.status == OutboxStatus.pending, OutboxEvent.available_at <= sa.func.now())
            .order_by(OutboxEvent.created_at)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        ).all()
        for event in events:
            now = datetime.now(UTC)
            if event.event_type != INGEST_EVENT:
                event.status = OutboxStatus.failed
                event.last_error = f"Unknown event type {event.event_type}"
                continue
            version_id = event.payload["version_id"]
            version = session.get(DocumentVersion, event.aggregate_id)
            document = session.get(Document, version.document_id) if version else None
            try:
                if version is not None and version.status == DocumentStatus.uploaded:
                    version.status = DocumentStatus.queued
                    # Announce before enqueueing so "queued" can never arrive after the worker's "processing".
                    publish(
                        str(document.business_id),
                        {
                            "type": "document.status",
                            "business_id": str(document.business_id),
                            "document_id": str(document.id),
                            "version_id": str(version.id),
                            "status": DocumentStatus.queued.value,
                            "chunk_count": 0,
                            "error": None,
                        },
                    )
                enqueue(version_id)
                event.status = OutboxStatus.dispatched
                event.dispatched_at = now
                dispatched += 1
            except Exception as exc:  # broker unavailable: keep the row and back off
                event.attempts += 1
                event.last_error = str(exc)[:1000]
                if version is not None and version.status == DocumentStatus.queued:
                    version.status = DocumentStatus.uploaded
                if event.attempts >= MAX_ATTEMPTS:
                    event.status = OutboxStatus.failed
                    if version is not None:
                        version.status = DocumentStatus.failed
                        version.error = "Could not schedule processing"
                else:
                    event.available_at = now + timedelta(seconds=backoff_seconds(event.attempts))
                logger.warning("Dispatch of outbox %s failed (attempt %d): %s", event.id, event.attempts, exc)
    return dispatched


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()  # needs only DATABASE_URL and REDIS_URL: no secrets to check
    engine = create_sync_engine_for(settings)
    redis_client = make_sync_redis(settings.redis_url)

    def publish(business_id: str, payload: dict) -> None:
        publish_business_event_sync(redis_client, business_id, payload)

    running = True

    def stop(*_args) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info("Outbox dispatcher started (poll every %.1fs)", settings.outbox_poll_interval_s)
    while running:
        try:
            if dispatch_once(engine, celery_enqueue, publish):
                continue  # drain backlog without sleeping
        except Exception:
            logger.exception("Dispatcher iteration failed")
        time.sleep(settings.outbox_poll_interval_s)
    engine.dispose()
    logger.info("Outbox dispatcher stopped")


if __name__ == "__main__":
    main()
