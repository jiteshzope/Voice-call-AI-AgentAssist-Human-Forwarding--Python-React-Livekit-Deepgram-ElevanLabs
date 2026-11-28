# Fixes applied on 2026-11-28 (hardening pass)

Scope: unhandled errors, unexpected participant departures, process failures, and database / Redis practice,
found by a full code read plus the ChatGPT review chats. Eight commits on `main` (a781236 → 5fc01b5). Full item
list with status: `docs/plan/hardening-audit.md`; test evidence: `docs/verification/hardening.md`.

## 1. LiveKit webhooks (new) — participant departures

Problem: after the AI handed a call to a human and left the room, nothing observed the room any more. A caller
closing the tab, a receptionist losing their connection, or a crashed agent left the call `human_active` forever
and the receptionist `busy` for 4 hours.

Fixes:
- `POST /webhooks/livekit` (`backend/app/api/webhooks.py`): verifies LiveKit's signed JWT over the raw body,
  de-duplicates by event id (Redis `SET NX EX`, 1 h), correlates via room name `call-{uuid}`, handles
  `participant_joined`, `participant_left`, `room_finished`.
- Caller leaves → `end_call("customer_disconnected")` (idempotent).
- Receptionist leaves during `joining | human_connecting | human_active` → 20 s rejoin grace (page reload is a
  reconnect); not back → `end_call("receptionist_disconnected")`, receptionist released.
- Agent leaves: in `human_active` expected (ignored); in `human_connecting` → line opened to the human
  (`force_human_active`); in the AI phase → 15/20 s grace, then `end_call("agent_disconnected")`.
- `room_finished` → `end_call("room_closed")`.
- Joined participants recorded in the call hash (`receptionist_in_room`, `agent_in_room`); `receptionist-ready`
  checks the flag first and only falls back to LiveKit's list-participants API.
- Caller UI (`CallScreen.tsx`) ends the screen as soon as the polled status says `ended`, with a reason-specific
  message; `/api/calls/{id}/status` now returns `end_reason`.
- Deployment guide §1.3 documents the LiveKit Cloud webhook setup (must be configured after deploy).

## 2. Handoff state machine — timeouts and crash windows

- Deadline sorted set `handoff:deadlines` now holds typed members `kind|call_id|handoff_id` for kinds
  `offer`, `join`, `aistop`, `rejoin-receptionist`, `rejoin-agent`; the per-process sweeper dispatches by kind.
- `CLAIM` Lua writes the offer deadline in the same script as the claim (crash between claim and ZADD could
  previously leave a receptionist reserved and a caller on hold forever).
- New `joining` timeout (`HANDOFF_JOIN_TIMEOUT_S`, 45 s): accepted but never in the room → released, next
  receptionist rung (`handoff_join_timeout` event).
- New `human_connecting` timeout (`AI_STOP_TIMEOUT_S`, 15 s): AI never confirmed it stopped → forced to
  `human_active`, receptionist notified so their microphone opens.
- `TRANSITION`, `AI_STOPPED`, `RELEASE` Lua scripts swap/remove deadlines atomically with the state change.
- Handoff failures are recorded in the call hash (`handoff_failed_at`, `handoff_failure`) so the voice session
  learns about them even if the pub/sub message is lost.
- `_db_update` never resurrects an ended call in Postgres; idempotent `accept` retries (Lua result 2) rewrite the
  Postgres mirror (`assigned_receptionist_id`, status) without duplicating the event; `complete` also accepts the
  live Redis `receptionist_id`.

## 3. Call start / end atomicity, stale calls

- `end_call`: Postgres row lock stays the idempotency guard; new `END_CALL` Lua snapshots and closes the live
  Redis state in one step (a receptionist claimed in the same instant is still released); hooks run in
  try/except; LiveKit room deletion always attempted, bounded to 10 s.
- `start_call`: routing hash and its TTL written in one MULTI; if Redis fails the call row is closed
  (`redis_unavailable`) and the caller gets 503 instead of ringing into nothing.
- Stale-call reaper (every 60 s, one process via Redis lock): ends calls older than `CALL_MAX_DURATION_S` (4 h)
  or whose Redis record vanished (`state_lost`) more than 10 min after start.
- Migration 0007: partial index `ix_calls_active` (status <> 'ended'), CHECK constraint on `calls.status`,
  `ix_outbox_pending` made partial (status = 'pending'), `ix_outbox_dispatched_at`,
  `document_versions.processing_started_at`. Applied to Neon (revision 0007, NEON READY).

## 4. Voice worker (LiveKit Agents job)

- `InternalApi`: idempotent calls (worker-ready, context, transcript, customer, slots, search, ai-stopped, end)
  retried on connection errors and 502/503/504 (0.3 s, 0.8 s, 2 s); bookings and handoff requests sent once.
- Control loop (`control.py`): driven from the call hash only; tolerates Redis errors with backoff (gives up as
  `lost` after ~30 s); returns `superseded` / `lost` / `ended` / `handed_off`; `ai-stopped` acknowledgement is best
  effort (the API deadline covers the rest).
- `agent.py`: startup failure (context load, registration timeout) → best-effort `end_call("agent_startup_failed")`
  + shutdown; control loop ending for any reason shuts the job down (a superseded AI no longer keeps talking);
  background tasks keep references and log exceptions; shutdown cancels the control task and flushes the
  transcript; transcript drain survives a dropped line.
- All Redis clients (API, voice job, dispatcher, ingestion) built by `app/redis_client.py` with socket timeouts
  (2 s connect / 5 s), health check every 30 s, 3 retries with exponential backoff.

## 5. Redis practice

- Call-start rate limiter: INCR + EXPIRE NX in one MULTI (a crash between them could lock an IP forever); new
  global cap `CALL_START_LIMIT_GLOBAL_PER_MINUTE` (60) because the per-IP key trusts proxy headers.
- Removed the write-only, never-expiring `receptionists` set.
- Heartbeat refresh writes the `wsconn:user:*` hash and its TTL in one MULTI (could previously recreate the hash
  without an expiry).
- WebSocket gateway: a socket is removed from the process registry on every exit path, including a Redis error
  while registering.
- Login lockout decides on the INCR result, so parallel failed attempts cannot exceed the limit.
- `/api/health` reports the pub/sub relay task (`realtime`), 503 if it died.

## 6. Dispatcher / Celery

- Outbox purge: dispatched rows deleted after 7 days (failed rows kept).
- Stuck `processing` document versions (older than hard time limit + visibility timeout + margin) marked failed
  with "Processing did not finish; please upload the file again" and the owner notified.
- Ingestion redelivery guard: a task redelivered more than twice because its worker keeps dying is failed
  ("crashed repeatedly") instead of looping forever (explicit `max_retries` never counted redeliveries).
- Celery: `worker_cancel_long_running_tasks_on_connection_loss`, broker socket timeouts/keepalive/health check,
  unlimited broker reconnects.

## 7. Environment

- Local Redis host port moved 56379 → 46379: enabling virtualization made Hyper-V reserve TCP 56290–56389.
  Postgres (55432) sits in the same dynamic range and may need the same treatment if it ever fails to bind.

## Verification

ruff clean · backend pytest 254 passed (7 paid/live deselected) · 28 new tests · frontend tsc + vitest clean
(18) · Playwright e2e 18 passed / 4 skipped · live voice handoff e2e (real LiveKit, Deepgram, ElevenLabs) 2 passed
· no errors in the api/voice logs during the live run · Neon at 0007.

## Deliberately not changed

- Document versioning / delete endpoints (product features, not robustness).
- Voice latency tuning (needs live measurement).
- Parallel semantic + keyword retrieval (shares one DB session; gain not worth a second connection per search).

## Still to do by you

- Configure the LiveKit Cloud webhook: Settings → Webhooks → `https://<api-domain>/webhooks/livekit`, signed
  with `LIVEKIT_API_KEY` (deployment.md §1.3).
- S3 IAM user still lacks `s3:DeleteObject` (pre-existing).

## 8. Follow-ups done later the same day (on request)

- **Document delete endpoint** `DELETE /api/business/documents/{id}`: one Postgres transaction deletes the document,
  versions and chunks (retrieval stops seeing it immediately) and writes a `document.purge_s3` outbox event with the
  S3 keys; the dispatcher deletes the objects with retry/backoff (idempotent, so a partial failure just finishes
  later). Other businesses get 404; receptionists have no delete route. `document.deleted` realtime event; the
  owner's Knowledge base page has a Delete button with confirmation and drops rows live. An ingestion task that is
  still running for a deleted version returns "missing" instead of crashing on the vanished row.
- **Concurrent hybrid retrieval**: keyword search runs on the request session while the embedding API call and the
  pgvector search run on a second session from the same engine (`asyncio.gather`); results identical to the
  sequential order (tested). Latency per search: max(embed + vector, keyword) instead of the sum.
- Verified: backend document/ingestion/RAG suites, frontend tsc + vitest, Playwright knowledge specs (upload,
  download, delete with confirmation, search), live S3 delete against the real bucket.
