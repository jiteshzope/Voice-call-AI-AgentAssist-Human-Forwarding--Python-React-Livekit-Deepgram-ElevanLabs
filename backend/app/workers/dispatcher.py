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
from opentelemetry import trace
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import create_sync_engine_for
from app.models.knowledge import Document, DocumentStatus, DocumentVersion, OutboxEvent, OutboxStatus
from app.realtime.channels import publish_business_event_sync
from app.redis_client import make_sync_redis
from app.services.documents import INGEST_EVENT, PURGE_EVENT
from app.telemetry import configure as configure_telemetry
from app.telemetry import instrument as otel
from app.telemetry import metrics as tm
from app.telemetry.context import extract_context

logger = logging.getLogger("voiceai.dispatcher")
tracer = trace.get_tracer("voiceai.dispatcher")

MAX_ATTEMPTS = 10
BATCH_SIZE = 20

Enqueue = Callable[[str], None]
Publish = Callable[[str, dict], None]
Purge = Callable[[list[str]], None]


def celery_enqueue(version_id: str) -> None:
    from app.workers.celery_app import INGESTION_QUEUE
    from app.workers.ingestion import ingest_document_version

    # enqueued_at lets the worker measure how long the task waited in Redis (queue lag).
    ingest_document_version.apply_async(args=[version_id], kwargs={"enqueued_at": time.time()}, queue=INGESTION_QUEUE)


def s3_purge(keys: list[str]) -> None:
    from app.services.storage import S3Storage

    S3Storage(get_settings()).delete_objects(keys)


def backoff_seconds(attempts: int) -> int:
    return min(2**attempts, 600)


def _dispatch_ingest(session: Session, event: OutboxEvent, enqueue: Enqueue, publish: Publish) -> None:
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
        enqueue(event.payload["version_id"])
    except Exception:
        if version is not None and version.status == DocumentStatus.queued:
            version.status = DocumentStatus.uploaded
        if version is not None and event.attempts + 1 >= MAX_ATTEMPTS:
            version.status = DocumentStatus.failed
            version.error = "Could not schedule processing"
        raise


HANDLERS = {INGEST_EVENT: "ingest", PURGE_EVENT: "purge"}


def dispatch_once(
    engine: sa.Engine, enqueue: Enqueue, publish: Publish, batch_size: int = BATCH_SIZE, purge: Purge | None = None
) -> int:
    """Dispatch up to `batch_size` due outbox rows. Returns how many were handled.

    Every handler is at-least-once: a crash after the side effect but before the commit replays the row, and both
    handlers are idempotent (ingestion checks the version's state; S3 deletes are idempotent)."""
    purge = purge or s3_purge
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
            # The span continues the trace of the API request that wrote the row (payload["trace"]), so the
            # upload, this dispatch, the Celery publish and the ingestion task form one trace; its start time
            # minus the row's creation is the outbox wait.
            with tracer.start_as_current_span(
                "outbox.dispatch",
                context=extract_context(event.payload),
                kind=trace.SpanKind.CONSUMER,
                attributes={
                    "outbox.id": str(event.id),
                    "outbox.event_type": event.event_type,
                    "outbox.attempt": event.attempts + 1,
                    "aggregate_id": str(event.aggregate_id),
                },
            ) as span:
                dispatched += int(_dispatch_event(session, event, enqueue, publish, purge, span))
    return dispatched


def _dispatch_event(
    session: Session, event: OutboxEvent, enqueue: Enqueue, publish: Publish, purge: Purge, span: trace.Span
) -> bool:
    now = datetime.now(UTC)
    labels = {"event_type": event.event_type}
    if event.event_type not in HANDLERS:
        event.status = OutboxStatus.failed
        event.last_error = f"Unknown event type {event.event_type}"
        span.set_status(trace.StatusCode.ERROR, event.last_error)
        tm.outbox_dispatched.add(1, {**labels, "result": "failed"})
        return False
    try:
        if event.event_type == INGEST_EVENT:
            span.set_attribute("version_id", event.payload.get("version_id", ""))
            span.set_attribute("document_id", event.payload.get("document_id", ""))
            _dispatch_ingest(session, event, enqueue, publish)
        else:
            span.set_attribute("document_id", event.payload.get("document_id", ""))
            purge(list(event.payload.get("s3_keys", [])))
        event.status = OutboxStatus.dispatched
        event.dispatched_at = now
        wait_s = max(0.0, (now - event.created_at).total_seconds()) if event.created_at else 0.0
        span.set_attribute("outbox.wait_s", wait_s)
        tm.outbox_wait.record(wait_s, labels)
        tm.outbox_dispatched.add(1, {**labels, "result": "ok"})
        return True
    except Exception as exc:  # broker or S3 unavailable: keep the row and back off
        event.attempts += 1
        event.last_error = str(exc)[:1000]
        if event.attempts >= MAX_ATTEMPTS:
            event.status = OutboxStatus.failed
            result = "failed"
        else:
            event.available_at = now + timedelta(seconds=backoff_seconds(event.attempts))
            result = "retry"
        span.record_exception(exc)
        span.set_status(trace.StatusCode.ERROR, f"dispatch {result}")
        tm.outbox_dispatched.add(1, {**labels, "result": result})
        logger.warning("Dispatch of outbox %s failed (attempt %d): %s", event.id, event.attempts, exc)
        return False


HOUSEKEEPING_INTERVAL_S = 60
DISPATCHED_RETENTION_DAYS = 7
# A version may sit in "processing" for at most the Celery hard time limit plus the broker's redelivery delay
# (visibility timeout) for a worker that was killed; anything older is stuck for good.
STUCK_PROCESSING_S = 1800 + 3600 + 300


def purge_dispatched(engine: sa.Engine, retention_days: int = DISPATCHED_RETENTION_DAYS) -> int:
    """Delete dispatched outbox rows older than the retention period (failed rows are kept for inspection)."""
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    with Session(engine) as session, session.begin():
        result = session.execute(
            sa.delete(OutboxEvent).where(
                OutboxEvent.status == OutboxStatus.dispatched, OutboxEvent.dispatched_at < cutoff
            )
        )
    return result.rowcount or 0


def fail_stuck_processing(engine: sa.Engine, publish: Publish, max_age_s: int = STUCK_PROCESSING_S) -> int:
    """Mark versions that have been "processing" for longer than any worker could legitimately take as failed, with a
    message the owner can act on (re-upload). Covers a worker that was killed and whose task was never redelivered."""
    cutoff = datetime.now(UTC) - timedelta(seconds=max_age_s)
    events: list[tuple[str, dict]] = []
    with Session(engine) as session, session.begin():
        stuck = session.scalars(
            sa.select(DocumentVersion)
            .where(
                DocumentVersion.status == DocumentStatus.processing,
                sa.func.coalesce(DocumentVersion.processing_started_at, DocumentVersion.created_at) < cutoff,
            )
            .with_for_update(skip_locked=True)
        ).all()
        for version in stuck:
            document = session.get(Document, version.document_id)
            version.status = DocumentStatus.failed
            version.error = "Processing did not finish; please upload the file again"
            version.processed_at = datetime.now(UTC)
            events.append(
                (
                    str(document.business_id),
                    {
                        "type": "document.status",
                        "business_id": str(document.business_id),
                        "document_id": str(document.id),
                        "version_id": str(version.id),
                        "status": DocumentStatus.failed.value,
                        "chunk_count": version.chunk_count,
                        "error": version.error,
                    },
                )
            )
    for business_id, payload in events:
        publish(business_id, payload)
        tm.ingestion_jobs.add(1, {"result": "stuck"})
        logger.warning("Document version %s was stuck in processing; marked failed", payload["version_id"])
    return len(events)


def outbox_gauge_readers(engine: sa.Engine):
    """Callbacks for the pending-rows gauges; each runs one tiny query on the metric export thread."""

    def pending_count() -> int | None:
        try:
            with engine.connect() as conn:
                return int(
                    conn.execute(
                        sa.select(sa.func.count())
                        .select_from(OutboxEvent)
                        .where(OutboxEvent.status == OutboxStatus.pending)
                    ).scalar_one()
                )
        except Exception:
            return None

    def oldest_pending_age_s() -> float | None:
        try:
            with engine.connect() as conn:
                oldest = conn.execute(
                    sa.select(sa.func.min(OutboxEvent.created_at)).where(OutboxEvent.status == OutboxStatus.pending)
                ).scalar_one()
        except Exception:
            return None
        return 0.0 if oldest is None else max(0.0, (datetime.now(UTC) - oldest).total_seconds())

    return pending_count, oldest_pending_age_s


def housekeeping(engine: sa.Engine, publish: Publish) -> None:
    try:
        purged = purge_dispatched(engine)
        if purged:
            logger.info("Purged %d dispatched outbox rows", purged)
    except Exception:
        logger.exception("Outbox purge failed")
    try:
        fail_stuck_processing(engine, publish)
    except Exception:
        logger.exception("Stuck-processing check failed")


def main() -> None:
    settings = get_settings()  # needs only DATABASE_URL and REDIS_URL: no secrets to check
    configure_telemetry("dispatcher", settings)  # also installs the console log handler
    otel.instrument_process()
    otel.instrument_celery()  # publisher side: the task message carries this trace's context
    engine = create_sync_engine_for(settings)
    otel.instrument_engine(engine)
    tm.register_outbox_gauges(*outbox_gauge_readers(engine))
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
    next_housekeeping = 0.0
    while running:
        if time.monotonic() >= next_housekeeping:
            housekeeping(engine, publish)
            next_housekeeping = time.monotonic() + HOUSEKEEPING_INTERVAL_S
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
