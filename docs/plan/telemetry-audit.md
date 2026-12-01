# Telemetry audit: is it sufficient, and does it tell the truth?

Source: user request (2026-12-01): check that the critical workflows have sufficient telemetry, add what is missing,
verify locally and for the deployed services. Builds on `docs/plan/telemetry.md` (its acceptance criteria stay as
they are).

Method: every claim below was reproduced before it was written down (stored local data, in-memory exporters, the
committed Alloy config in a container, the public endpoints of the deployed API).

## Part A — defects in the telemetry that already exists

| # | Defect | Evidence (2026-12-01, before any change) |
|---|---|---|
| D1 | Panels built on `increase()` / `rate()` show **0 / NaN** for events that happened. Neither sees the first value of a series, and a voice process lives for one call, so its counters and histograms only ever have a first value. LiveKit's per-turn latencies are flushed at session end and suffer the same. | stored `voiceai_voice_jobs_total` = 1, `increase()` = 0; tool calls 1 → 0; handoff requests 1 → 0; ingestion jobs 1 → 0; p95 voice startup = NaN. "Voice jobs that failed to start" can never turn red. |
| D2 | Bars use `increase(x[$__interval])` without a minimum step: at a 1 h range the window is about one sample wide and evaluates to nothing. | window 15 s, export interval 15 s |
| D3 | `service.instance.id` = `<replica>:<pid>`; pids repeat after a container restart, so a counter reset lands inside one series. | code |
| D4 | LiveKit stamps `job_id` and `room_id` on every one of its metrics: hundreds of new series per call, against Grafana Cloud's 10k free series. | labels in Prometheus |
| D5 | Redaction treats every key containing `token` as a secret. Spans lose `gen_ai.usage.*_tokens`; in Alloy the label `gen_ai.token.type` is deleted **from metrics**, merging input and output into one series. | through the committed Alloy config, series 10 (input) and 7 (output) arrive as one series, 10 |
| D6 | **Privacy (violates AC-T3):** database errors export the caller's data. SQLAlchemy appends statement parameters, Postgres appends `DETAIL: Key (email)=(…)`; both reach span status, span events and log records. Only attribute *keys* were redacted, never text. | e-mail found in exported spans and logs, phone number in exported logs |
| D7 | Tracebacks of unhandled API errors never reach Loki: uvicorn's loggers do not propagate to the root handler. | `uvicorn.error` record not exported |
| D8 | A Celery prefork child exits through `os._exit`, so `atexit` never flushes its last spans and metrics. | code |
| D9 | Dashboards cannot separate environments: local and production data in one stack are summed. | code |

## Part B — critical workflows without sufficient telemetry

| Workflow | Question that cannot be answered today | Added |
|---|---|---|
| Sign-in | Are people being locked out? Is someone guessing passwords? | `auth.logins{role,result}` |
| Call start | Why did a call not start? (only successes are counted) | `calls.start_failed{reason}` |
| Call in progress | How many calls are live, in which state? | `calls.active{state}` gauge (dispatcher) |
| Voice session | Did Deepgram / OpenAI / ElevenLabs fail mid-call? Did the session die and leave the caller in silence? When did the caller first hear the AI? Were transcript lines lost? Was the API retried? | `voice.provider_errors{provider,recoverable}`, `voice.sessions_closed{reason}`, `voice.first_audio`, `voice.transcript_dropped`, `voice.api_retries{operation}` |
| Booking | How many bookings, by whom, how many lost to a conflict? | `bookings{action,by,outcome}`, spans `booking.book` / `booking.cancel` |
| Handoff | How fast do receptionists answer? Are acceptances rejected as stale? Is anybody online or everybody busy? Did the ring reach a browser at all? | `handoff.offer_response{outcome}`, `handoff.rejected{transition}`, `receptionists{state}` gauge, `realtime.deliveries{kind,result}` |
| Realtime gateway | Rejected tickets, why sockets close | `ws.rejected{reason}`, `ws.closed{role,reason}` |
| Knowledge search (used mid-call) | Latency per caller and stage, searches that found nothing, LLM failures hidden by the fallback | `rag.search_duration{caller}`, `rag.searches{caller,outcome}`, `rag.llm_failures{operation}` |
| OpenAI outside the voice agent | Tokens (cost) and errors of embeddings, rerank, answers | `openai.tokens{operation,kind}`, `openai.errors{operation,kind}` |
| Documents | Rejected or failed uploads, deletions | `documents.uploads{outcome}`, `documents.deleted` |
| Outbox / Celery | Permanently failed rows; a dead ingestion worker (tasks pile up in Redis) | `outbox.failed` gauge, `ingestion.queue_depth` gauge |
| Background loops | Is the deadline sweeper, reaper, pub/sub relay or dispatcher loop alive? (failures were only log lines) | `background.errors{task}`, `background.last_success_age{task}` gauge |
| Processes | Memory growth (Railway kills at the limit), CPU, a blocked event loop | `process.memory.usage`, `process.cpu.time`, `event_loop.lag` |
| The telemetry itself | Is a deployed service exporting at all? | `/api/health` → `telemetry: off / starting / ok / failing` (never affects the status code); one log line per service when exporting starts working or starts failing |

Out of scope, recorded as follow-ups: browser telemetry (microphone / LiveKit connect failures need a public
ingest endpoint), alert rules, behaviour changes (this work only observes).

## Acceptance criteria (frozen)

- **AC-A1** Every count or percentile panel over application metrics includes the first value of a series. For a
  controlled run with short-lived processes, the number each panel reports equals the number of events produced
  (counters exact, histogram `_count` exact); verified by executing the committed panel queries.
- **AC-A2** Bar panels have a minimum step of at least 4 export intervals. `service.instance.id` is unique per
  process start.
- **AC-A3** LiveKit's metrics carry no `job_id` / `room_id` label; spans keep them.
- **AC-A4** Token *counts and types* survive in spans and metrics, in the process and through Alloy; keys that hold
  credentials (`…_token`, `authorization`, `password`, `api_key`, `cookie`, `secret`, phone numbers) are still removed
  in both places.
- **AC-A5** Exception text never exports personal data: e-mail addresses, phone numbers, SQL parameters, Postgres
  `DETAIL` values, JWTs, bearer tokens, WebSocket tickets and API keys are scrubbed from log bodies, log attributes,
  span events and span status; SQLAlchemy engines hide parameters. The surrounding message stays readable.
- **AC-A6** An unhandled API exception produces exactly one exported ERROR log record with the traceback and the
  request's `trace_id`, without the query string.
- **AC-A7** Telemetry of a Celery child is flushed when the child stops.
- **AC-B1** Every instrument in the Part B table is recorded on its success *and* failure paths with bounded labels
  (no ids, free text or numbers), covered by tests; the new spans carry `call_id` / `slot_id` / `business_id`.
- **AC-B2** `/api/health` reports the export state without changing its status code; export recovery and failure are
  each logged once per transition, in every service.
- **AC-B3** Telemetry failures cannot break a request, a call or a worker loop (gauge callbacks and heartbeat code
  swallow their errors); the existing suite stays green.
- **AC-C1** The dashboards show the new signals, every panel has a description, and an environment selector filters
  application metrics, logs and traces; JSON is generated from `build_dashboards.py`.
- **AC-C2** Local verification: document upload, call, handoff, booking, sign-in and failure traffic through the real
  stack appears with exact values in Prometheus, Tempo and Loki; a live voice call produces one complete trace.
- **AC-C3** The committed Alloy config, run with the real credentials, delivers traces, metrics and logs to Grafana
  Cloud with no failed sends.
- **AC-C4** Deployed verification, as far as the available access allows; whatever could not be verified is named.
