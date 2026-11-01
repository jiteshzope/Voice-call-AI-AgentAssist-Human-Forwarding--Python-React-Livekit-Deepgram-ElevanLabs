# F06 — Outbox dispatcher & Celery ingestion worker

## Goal
Uploaded document versions are reliably processed in the background into searchable chunks (embeddings + full-text)
and marked ready, with every status transition published for live UI updates.

## Scope
**In:** dispatcher process, Celery app/config, ingestion task, text extraction, chunking, embeddings provider
(openai/mock), `document_chunks` table + indexes, status transitions, Redis status events, retries & idempotency.
**Out:** delivering events to browsers (F07), retrieval (F08).

## Specification
- `document_chunks`: id, document_version_id, document_id, business_id, chunk_index, heading, page, content
  (with contextual header), token_count, embedding `vector(1536)`, embedding_model, `tsv tsvector GENERATED ALWAYS AS
  (to_tsvector('simple', content)) STORED`. Indexes: HNSW `vector_cosine_ops`, GIN on tsv, btree (business_id).
  Unique (document_version_id, chunk_index).
- Dispatcher (`python -m app.workers.dispatcher`): loop every `OUTBOX_POLL_INTERVAL_S` (1 s); `SELECT … FROM outbox
  WHERE status='pending' AND available_at<=now() ORDER BY created_at LIMIT 20 FOR UPDATE SKIP LOCKED`; enqueue
  `ingest_document_version(version_id)` on queue `ingestion`; mark `dispatched` + set version status `queued`; on
  broker error increment attempts and back off (`available_at += 2^attempts s`, max 10 attempts → `failed`).
  Multiple dispatchers never enqueue the same row twice.
- Celery: broker `REDIS_URL` (db index configurable), `task_acks_late=True`, `worker_prefetch_multiplier=1`,
  `visibility_timeout` > max task time, autoretry on transient errors (S3/network/embedding API) with exponential
  backoff, max 3 retries.
- Task: load version (skip if already `ready` — idempotent); status `processing`; download from S3; extract text
  (pypdf with page numbers, python-docx with heading styles, Markdown `#` headings, plain text); normalise whitespace;
  chunk: split into sections by headings, then into ~400-token windows with 60-token overlap (tiktoken
  `cl100k_base`), each chunk prefixed with a contextual header `Document: <title> | Section: <heading>`; embed in
  batches of ≤ 96; in **one transaction** delete existing chunks for the version, insert new chunks, set version
  `ready` (chunk_count, processed_at, embedding_model) and set `documents.active_version_id`. Empty extracted text →
  `failed` ("No extractable text"). After final retry → `failed` with error message.
- Every status change publishes `{"type":"document.status","business_id","document_id","version_id","status",
  "chunk_count","error"}` to Redis channel `events:business:{business_id}` (F07 routes it to sockets).
- Embedding provider interface `embed_texts(list[str]) -> list[list[float]]`: `openai` (text-embedding-3-small) and
  `mock` (deterministic feature-hashing of word unigrams/bigrams into 1536-d, L2-normalised).

## Test plan
- Unit: extractors per type (fixtures), chunker (heading sections, overlap, token limits, header prefix, no empty
  chunks), mock embedder determinism/normalisation, backoff calculation.
- Integration (Postgres + Redis + moto/real S3, Celery eager and real worker): dispatcher picks pending rows; two
  dispatchers concurrently → each row enqueued once; task produces chunks + ready status; re-running task does not
  duplicate chunks; failure path → failed with error; status events published in order
  `queued → processing → ready`.
- Live (marker `live`): one small document embedded with the real OpenAI model (cost < $0.001).
- E2E: covered with F07 (live status in UI).

## Acceptance criteria
- AC-06.1 An `outbox` row created by an upload is dispatched within 3 s of the dispatcher running; the version moves
  `uploaded → queued → processing → ready`.
- AC-06.2 Two dispatcher instances running concurrently enqueue each outbox row exactly once.
- AC-06.3 A ready version has ≥ 1 chunk; every chunk has business_id, document_id, version id, contextual header,
  token_count ≤ 450, a 1536-d embedding, embedding_model and a populated tsvector.
- AC-06.4 Re-executing the ingestion task for the same version leaves the chunk count unchanged (idempotent).
- AC-06.5 A document with no extractable text, or a permanently failing step, ends in `failed` with a human-readable
  error; transient failures are retried with backoff.
- AC-06.6 Each status transition is published on `events:business:{business_id}` in order.
- AC-06.7 The Celery worker runs as a separate process (`celery -A app.workers.celery_app worker -Q ingestion`) and
  processes a real uploaded document end to end against real S3 and the real embedding model (live run).
