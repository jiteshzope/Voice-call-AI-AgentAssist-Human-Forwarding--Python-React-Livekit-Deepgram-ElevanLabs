# Hardening audit: robustness, concurrency, LiveKit webhooks, DB/Redis practice

Source: user request (2026-11-28) to scan the code for unhandled errors, participant departures, process
failures and bad DB/Redis practice, fix everything and commit per theme. Inputs: ChatGPT review chats
(`https://chatgpt.com/share/6b0ac490-ef24-83ed-acfc-db926da624d5`, nested
`https://chatgpt.com/share/6b065ad4-26a0-83ee-9cdb-833c427f6a5f`, decoded from the page HTML) plus a full
read of `backend/app`, migrations, tests and the frontend call code.

Status legend: `[ ]` open · `[x]` fixed and verified · `[-]` deliberately not changed (reason given).

## 1. LiveKit webhooks and participant departures (highest impact)

- [x] **W1 No LiveKit webhook endpoint.** After the AI job leaves (handoff), nobody watches the room: a customer
  closing the tab in `human_active`, or a receptionist losing their connection, leaves the call `human_active`
  forever and the receptionist `busy` for 4 h. Fix: `POST /webhooks/livekit` verifying the LiveKit JWT
  (`api.WebhookReceiver(api.TokenVerifier(key, secret))`, body sha256), dedupe by `event.id` in Redis
  (`SET NX EX`), correlate via room name `call-{uuid}`. Handle `participant_left`, `participant_joined`,
  `room_finished`. Document the LiveKit Cloud setting (Settings → Webhooks → `https://<api>/webhooks/livekit`).
- [x] **W2 Customer leaves** (`participant_left`, identity `customer-*`) → `end_call("customer_disconnected")`
  (idempotent; the agent's own handler covers the AI phase only).
- [x] **W3 Receptionist leaves** in `joining|human_connecting|human_active` → grace deadline (20 s) in the
  deadlines zset; `participant_joined` of the same receptionist cancels it; sweeper ends the call
  `receptionist_disconnected` if not back (page reload is a reconnect, so no instant end).
- [x] **W4 Agent participant leaves** (kind AGENT): in `human_active` expected (ignore); in `human_connecting`
  treat as AI stopped (force `human_active`, notify receptionist); in `initiated|ai_active|offered|joining` →
  grace deadline (15 s) then `end_call("agent_disconnected")` unless an agent rejoined.
- [x] **W5 `room_finished`** → `end_call("room_closed")` idempotently (covers empty-room timeout and external deletion).
- [x] **W6 `participant_joined` receptionist** → `HSET call receptionist_in_room`; `receptionist-ready` checks the
  flag first and falls back to the LiveKit `list_participants` call (fewer API round trips).
- [x] **W7 Caller UI**: when polled state is `ended`, disconnect from LiveKit and show "Call ended" (today only
  `onDisconnected` ends the screen; `delete_room` is best-effort).

## 2. Handoff state machine: timeouts and crash windows

- [x] **H1 CLAIM → ZADD not atomic** (ChatGPT A1/C1): crash between them = offer never expires. Move the
  deadline ZADD into the CLAIM Lua script (KEYS[4] = deadlines zset).
- [x] **H2 No `joining` timeout**: receptionist accepts but never joins → call stuck. Add join deadline
  (`HANDOFF_JOIN_TIMEOUT_S`, 45 s) → release with reason `join_timeout` and offer the next receptionist.
- [x] **H3 No `human_connecting` timeout**: if the AI job died before `ai-stopped`, the receptionist's mic never
  opens. Add deadline (15 s) → force `human_active` (`ai_stop_timeout`), notify receptionist.
- [x] **H4 Deadline members** become `kind|call_id|handoff_id` (kinds: offer, join, aistop, rejoin-receptionist,
  rejoin-agent); sweeper dispatches by kind. (ChatGPT A2: the sweeper-crash-after-ZREM window is closed by a
  periodic reconciliation, see R3.)
- [x] **H5 `handoff.failed` has no stored fallback** (ChatGPT C3): write `handoff_failed_at`/`last_failure` into
  the call hash so the control loop's reconcile read sees it when the pub/sub message is lost.
- [x] **H6 Idempotent `accept` retry (result 2) skips the DB update** → `assigned_receptionist_id` never set if the
  first DB write failed → `complete` returns 403 forever. Apply DB field updates for results 1 and 2 (event only
  on 1); `complete` also accepts the live Redis `receptionist_id`.
- [x] **H7 `_db_update` can overwrite `ended`** in Postgres (release/fail racing with end_call). Guard: never
  change status once `ended`.

## 3. Call end and start atomicity

- [x] **E1 `end_call` order**: DB first, Redis `HSET state=ended` later, snapshot taken in between → a concurrent
  CLAIM can still reserve a receptionist whose busy key then leaks. Fix: Lua `END_CALL` that atomically snapshots
  the hash and sets `state=ended,end_reason` (returns previous snapshot, or nil if already ended); DB row lock
  stays the idempotency guard; hooks run from the atomic snapshot; hooks wrapped in try/except so `delete_room`
  always runs; `delete_room` bounded by a timeout.
- [x] **E2 `start_call`**: DB commit then separate HSET + EXPIRE. Make HSET+EXPIRE one MULTI; if Redis fails, end
  the DB row (`redis_unavailable`) and return 503 instead of a dangling call.
- [x] **E3 Stale call reaper** (R3): every 60 s (Redis lock so one process runs it) end DB calls that are not
  `ended` but (a) older than `CALL_MAX_DURATION_S` (4 h, below the 6 h hash TTL) or (b) whose Redis hash vanished
  (`state_lost`). Needs partial index on active calls → migration 0007.

## 4. Voice worker robustness

- [x] **V1 Startup failures** (`api.context`, `worker_ready` timeout) currently raise and leave the caller in
  silence. Wrap: best-effort `end_call("agent_startup_failed")`, `ctx.shutdown()`.
- [x] **V2 `superseded` result is ignored** → old session keeps talking. Shut the job down.
- [x] **V3 Control loop has no Redis/API retry**: one Redis hiccup kills supervision. Retry with backoff; after
  repeated failures end gracefully. `ai_stopped` retried (then shutdown anyway; H3 covers the rest).
- [x] **V4 Fire-and-forget tasks** (`_end`, transcript drain) lack references/exception handling; drain dies on a
  non-`InternalApiError`. Keep references, log, keep draining.
- [x] **V5 Shutdown callback** does not cancel the control task or the recorder → errors against closed clients.
- [x] **V6 Redis client in the job has no socket timeouts/health check.** Add timeouts, `health_check_interval`,
  retry policy. Same for the API's shared client and the sync clients (dispatcher, ingestion).
- [x] **V7 `InternalApi` retries** for idempotent calls (connection errors / 5xx) with small backoff.

## 5. Redis practice

- [x] **R1 `ratelimit:callstart` INCR/EXPIRE not atomic** (ChatGPT A4) → IP locked forever. Pipeline with
  `EXPIRE NX`. Add a global per-minute cap too (proxy-spoofable client IP behind Railway).
- [x] **R2 `receptionists` set is write-only, grows forever** (ChatGPT E1). Remove it.
- [x] **R3 `refresh_connection`: EXPIRE then HSET** can recreate `wsconn:user:*` without TTL. HSET then EXPIRE in a
  MULTI.
- [x] **R4 Gateway registry leak**: `registry.add` + `register_connection` run before the `try`; a Redis error
  leaves a dead socket in the registry. Move inside try/finally.
- [x] **R5 Login counter check-then-act** (ChatGPT A3): decide on the INCR result. Minor; fix while there.
- [x] **R6 `/api/health`** also reports the pub/sub subscriber task state.

## 6. Database practice

- [x] **D1 Migration 0007**: partial index `ix_calls_active (started_at) WHERE status <> 'ended'`; partial index
  `ix_outbox_pending` → `WHERE status='pending'` (ChatGPT D3); CHECK constraint on `calls.status` values (ChatGPT
  D4). Rewriting old migrations is allowed (not in production) but a new revision is cleaner; Neon must be
  re-migrated afterwards (`uv run python -m app.scripts.neon_setup`).
- [x] **D2 Outbox purge**: dispatcher deletes `dispatched` rows older than 7 days (keeps `failed`).
- [x] **D3 Stuck `processing` versions** (worker SIGKILL, 1 h visibility timeout): dispatcher marks versions in
  `processing` longer than 2 × task time limit as failed with a clear message and publishes the status.
- [x] **D4 Document delete endpoint** (ChatGPT D2), added 2026-11-28 on request: `DELETE /api/business/documents/{id}`
  cascades in one transaction and purges S3 through the outbox (retried); UI button with confirmation; in-flight
  ingestion of a deleted version stops quietly. Document *versioning* (ChatGPT D1) remains out of scope.

## 7. Celery / kombu

- [x] **C1** `worker_cancel_long_running_tasks_on_connection_loss=True`, broker `socket_timeout`,
  `socket_connect_timeout`, `health_check_interval`, `retry_on_timeout`; visibility timeout documented against
  task time limit (ChatGPT C4/C5: redelivery after a crash is not capped by `max_retries`; add a delivery-count
  guard via `self.request.delivery_info['redelivered']` → fail fast on a second redelivery).

## 8. Performance (small, safe)

- [x] **P1** Hybrid retrieval runs concurrently (ChatGPT G2), added 2026-11-28 on request: the keyword search runs on the
  caller's session while the embedding call + vector search run on a second session from the same engine; latency
  is max(embed + vector, keyword) instead of the sum.
- [-] **P2** Voice latency tuning (ChatGPT G1): behaviour change needing live tests; not part of this pass.

## Verification plan

Backend: `uv run pytest` (needs Docker Postgres+Redis: `docker compose up -d postgres redis`), new tests for
webhooks (signed events), END Lua atomicity, deadline kinds (join/aistop/rejoin), reaper, rate limiter TTL.
Frontend: `npm test`, `npm run typecheck`. Playwright e2e only if the stack is up. Commit per theme.
