"""Document ingestion: S3 → extract → chunk → embed → pgvector, with status events at every transition."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import sqlalchemy as sa
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import create_sync_engine_for
from app.models.chunks import DocumentChunk
from app.models.knowledge import Document, DocumentStatus, DocumentVersion
from app.rag.chunking import chunk_sections
from app.rag.embeddings import Embedder, TransientEmbeddingError, get_embedder
from app.rag.extract import ExtractionError, extract
from app.realtime.channels import publish_business_event_sync
from app.redis_client import make_sync_redis
from app.services.storage import S3Storage
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


class TransientIngestionError(Exception):
    """Worth retrying (network, S3 throttling, embedding rate limits)."""


class PermanentIngestionError(Exception):
    """Retrying will not help (corrupt file, no text)."""


@dataclass
class IngestionDeps:
    engine: sa.Engine
    storage: S3Storage
    embedder: Embedder
    publish: Callable[[str, dict], None]
    redis: Any = None  # crash-loop guard counters; optional so tests can run without it


@lru_cache(maxsize=1)
def default_deps() -> IngestionDeps:
    settings: Settings = get_settings()
    redis_client = make_sync_redis(settings.redis_url)
    return IngestionDeps(
        engine=create_sync_engine_for(settings),
        storage=S3Storage(settings),
        embedder=get_embedder(settings),
        publish=lambda business_id, payload: publish_business_event_sync(redis_client, business_id, payload),
        redis=redis_client,
    )


MAX_REDELIVERIES = 2
REDELIVERY_COUNTER_TTL_S = 24 * 3600


def redelivery_exhausted(deps: IngestionDeps, version_id: str, redelivered: bool) -> bool:
    """A task that keeps being redelivered because its worker keeps dying (out of memory on a huge file, a native
    crash in a parser) is not covered by `max_retries`, which only counts explicit retries. Count redeliveries in
    Redis and give up after a few, so one poisonous document cannot occupy the worker forever."""
    if not redelivered or deps.redis is None:
        return False
    key = f"ingest:redelivered:{version_id}"
    try:
        count = int(deps.redis.incr(key))
        deps.redis.expire(key, REDELIVERY_COUNTER_TTL_S)
    except Exception:  # Redis trouble must not block ingestion itself
        logger.exception("Could not count redelivery of %s", version_id)
        return False
    return count > MAX_REDELIVERIES


def _event(version: DocumentVersion, business_id: uuid.UUID, status: DocumentStatus, error: str | None = None) -> dict:
    return {
        "type": "document.status",
        "business_id": str(business_id),
        "document_id": str(version.document_id),
        "version_id": str(version.id),
        "status": status.value,
        "chunk_count": version.chunk_count,
        "error": error,
    }


def _set_status(deps: IngestionDeps, version_id: uuid.UUID, status: DocumentStatus, error: str | None = None) -> None:
    with Session(deps.engine) as session, session.begin():
        version = session.get(DocumentVersion, version_id)
        if version is None:
            return
        document = session.get(Document, version.document_id)
        version.status = status
        version.error = error
        if status == DocumentStatus.processing:
            version.processing_started_at = datetime.now(UTC)
        if status == DocumentStatus.failed:
            version.processed_at = datetime.now(UTC)
        event = _event(version, document.business_id, status, error)
    deps.publish(event["business_id"], event)


def run_ingestion(version_id: str, deps: IngestionDeps | None = None) -> str:
    """Process one document version. Raises TransientIngestionError when a retry may succeed."""
    deps = deps or default_deps()
    vid = uuid.UUID(version_id)

    with Session(deps.engine) as session:
        version = session.get(DocumentVersion, vid)
        if version is None:
            logger.warning("Document version %s no longer exists", version_id)
            return "missing"
        if version.status == DocumentStatus.ready:
            return "already-ready"  # idempotent: a redelivered task must not duplicate work
        document = session.get(Document, version.document_id)
        business_id, document_id = document.business_id, document.id
        s3_key, content_type, title = version.s3_key, document.content_type, document.filename

    _set_status(deps, vid, DocumentStatus.processing)

    try:
        data = deps.storage.get_object_bytes(s3_key)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("NoSuchKey", "404", "AccessDenied"):
            raise PermanentIngestionError(f"Stored file is unavailable ({code})") from exc
        raise TransientIngestionError(f"S3 error: {code}") from exc
    except BotoCoreError as exc:
        raise TransientIngestionError(f"S3 connection error: {exc}") from exc

    try:
        sections = extract(content_type, data)
    except ExtractionError as exc:
        raise PermanentIngestionError(str(exc)) from exc
    chunks = chunk_sections(title, sections)
    if not chunks:
        raise PermanentIngestionError("No extractable text")

    try:
        vectors = deps.embedder.embed_texts([c.content for c in chunks])
    except TransientEmbeddingError as exc:
        raise TransientIngestionError(f"Embedding service unavailable: {exc}") from exc

    with Session(deps.engine) as session, session.begin():
        version = session.get(DocumentVersion, vid, with_for_update=True)
        if version is None:
            logger.info("Document version %s was deleted while it was being processed", version_id)
            return "missing"
        if version.status == DocumentStatus.ready:
            return "already-ready"
        # Replace (never append) so a retry after a partial failure cannot duplicate chunks.
        session.execute(sa.delete(DocumentChunk).where(DocumentChunk.document_version_id == vid))
        session.add_all(
            DocumentChunk(
                document_version_id=vid,
                document_id=document_id,
                business_id=business_id,
                chunk_index=chunk.index,
                heading=chunk.heading[:300] if chunk.heading else None,
                page=chunk.page,
                content=chunk.content,
                token_count=chunk.token_count,
                embedding=vector,
                embedding_model=deps.embedder.model_name,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        )
        version.status = DocumentStatus.ready
        version.chunk_count = len(chunks)
        version.embedding_model = deps.embedder.model_name
        version.processed_at = datetime.now(UTC)
        version.error = None
        session.execute(sa.update(Document).where(Document.id == document_id).values(active_version_id=vid))
        event = _event(version, business_id, DocumentStatus.ready)
    deps.publish(event["business_id"], event)
    logger.info("Ingested %s: %d chunks", version_id, len(chunks))
    return "ready"


def fail_version(version_id: str, message: str, deps: IngestionDeps | None = None) -> None:
    _set_status(deps or default_deps(), uuid.UUID(version_id), DocumentStatus.failed, message[:1000])


MAX_RETRIES = 3


@celery_app.task(bind=True, name="ingestion.ingest_document_version", max_retries=MAX_RETRIES)
def ingest_document_version(self, version_id: str) -> str:
    redelivered = bool((self.request.delivery_info or {}).get("redelivered"))
    if redelivery_exhausted(default_deps(), version_id, redelivered):
        logger.error("Ingestion of %s crashed repeatedly; giving up", version_id)
        fail_version(version_id, "Processing crashed repeatedly; the file may be too large or corrupt")
        return "failed"
    try:
        return run_ingestion(version_id)
    except PermanentIngestionError as exc:
        fail_version(version_id, str(exc))
        return "failed"
    except TransientIngestionError as exc:
        if self.request.retries >= self.max_retries:
            fail_version(version_id, f"Gave up after {self.max_retries} retries: {exc}")
            return "failed"
        countdown = min(60, 2 ** (self.request.retries + 1))
        logger.warning("Transient ingestion error for %s, retrying in %ss: %s", version_id, countdown, exc)
        raise self.retry(exc=exc, countdown=countdown) from exc
    except Exception as exc:  # unexpected bug: record it instead of leaving the version stuck in "processing"
        logger.exception("Unexpected ingestion failure for %s", version_id)
        fail_version(version_id, f"Unexpected error: {exc}")
        return "failed"
