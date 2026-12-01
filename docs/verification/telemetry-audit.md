# Verification: telemetry audit (docs/plan/telemetry-audit.md)

Run on 2026-12-01 on the branch `telemetry-audit`. Local stack: `docker compose up -d postgres redis observability`,
`python -m app.scripts.devstack --e2e --voice` (two API processes, dispatcher, Celery, voice worker), real LiveKit,
Deepgram and ElevenLabs for the live calls. Every run had its own `DEPLOYMENT_ENVIRONMENT`, so the numbers below belong
to exactly that run. Tests: `uv run pytest` → **355 passed, 7 deselected**.

## Found beyond the plan

| # | Finding | State |
|---|---|---|
| F1 | **Transcripts were exported.** LiveKit adopts a global OpenTelemetry logger provider and, when a session ends, emits every turn of the call through it (scope `chat_history`, attribute `chat_item.message.content`); `allow_pii=False` covers spans only. Any call the deployed voice worker handled since 2026-12-01 06:06 UTC (first deployment with `9512bd3`) sent its conversation to Grafana Cloud. (Checked afterwards: no call had run, 0 records.) | Fixed: our provider is not global; `chat_item.*` dropped in the process and in Alloy; test fails on the old code. Deployed with `a52b90e`. |
| F2 | 87 % of exported spans (1394 `ZRANGEBYSCORE`, 756 `SELECT`, 362 `PUBLISH` of 2887) were background polls. | Fixed: root sampler drops client spans without a parent; heartbeats report the loops. |
| F3 | The ingestion worker had no SQL spans (its engine was never instrumented) and every process logged an ERROR at start, because the global SQLAlchemy instrumentor rejects 2.1. | Fixed |
| F4 | httpx's INFO line per request exported full URLs including query strings. | Fixed: not exported; URLs in any text lose their query. |
| F5 | Prose in `secrets.txt` was parsed as a key and appeared, token included, in an error message. | Fixed: only `NAME=value` lines count; `export …` stays ignored. |
| F6 | Not telemetry, in hybrid search a failing embedding call leaves the parallel keyword query running on a session that is being closed (`IllegalStateChangeError`, connection lost). During an OpenAI outage this drains the API's pool of 15. `rag/retrieval.py::_retrieve_concurrently`: wait for both tasks before raising. | Fixed: both retrievers finish before the error is raised; see [connection-fixes.md](connection-fixes.md) |
| F7 | Not telemetry, httpx keeps idle connections 5 s, uvicorn closes them after 5 s; a request in that instant fails with `ReadError`. Bookings and handoff requests are sent once, so the agent would apologise. Start uvicorn with `--timeout-keep-alive 30`. | Fixed, together with a larger cause found on the way: see [connection-fixes.md](connection-fixes.md) |

The 2026-11-30 report (`telemetry.md`) passed T3, T4 and T9 wrongly: it checked transcripts in traces but not in logs, span
names but not per service, and that panel queries ran but not what they returned.

## Acceptance criteria

| AC | Result | Evidence |
|---|---|---|
| A1 first value counted | PASS | Before: `voice_jobs` 1 stored, panel 0; `tool_calls` 1 → 0; `handoff_requests` 1 → 0; p95 voice startup NaN. After: `panel_check` executes the 84 committed panels the way Grafana does and compares with known traffic. Exact for every one: 5 calls started (3 scripted + 2 live), 4 customer_hangup, 1 completed_by_receptionist, 2 voice jobs, 1 booking ok + 1 conflict, 1 offer accepted, 1 refused step, 1 `no_language_match`, 1 unknown number, 1 abandoned before the AI, 3 sign-ins by result, 1 upload stored + 1 rejected, 1 document ready, 1 search hit, 1 HTTP 500. |
| A2 step and identity | PASS | Every time series has `interval: 1m` (asserted by the check). `service.instance.id` = `<replica>:<pid>:<random>`; test compares two builds. |
| A3 no per-call labels | PASS | `test_livekit_metrics_lose_their_per_call_labels`; one stream per instrument. |
| A4 token counts survive | PASS | Through the committed Alloy config in a container: before, input 10 and output 7 arrived as **one** series `10` and the span lost `gen_ai.usage.input_tokens`; after, two series (10, 7) and the attribute present; `api_key`, `customer_phone`, `x-internal-token`, `lk.pii.*`, `gen_ai.input.*`, `url.query` removed in both. A test compares the Alloy expression with the Python one. |
| A5 exception text | PASS | Forced 500 (NUL byte in a transcript line that contains an e-mail and a phone number, secret in the query string) and a full live conversation: everything exported (58 log lines, 35 traces, 381 spans) searched; `Erika`, e-mail, phone, `secret-query`, `Guten Tag`, `book an appointment`, document text, `ticket=`, internal token, `[parameters`: **none found**. The traceback still names statement and constraint. |
| A6 one traceback with trace id | PASS | Loki: `Unhandled error in POST /internal/calls/520d4061…/transcript`, severity ERROR, trace `47e7924a…`; Tempo: the same trace, server span `STATUS_CODE_ERROR`. |
| A7 Celery child flush | PASS | Production image, prefork concurrency 2: task run, container stopped 0.7 s later; `voiceai_ingestion_jobs_total{result="missing"}` = 1 in Prometheus. (Windows only runs `--pool=solo`; this path had never been exercised.) |
| B1 workflow signals | PASS | `tests/integration/test_workflow_telemetry.py`, `tests/unit/test_telemetry_audit.py`: success and failure path of every instrument; `test_domain_metrics_have_bounded_labels` inspects every point the session recorded. |
| B2 export health | PASS | `/api/health` → `telemetry: ok`; with an unresolvable collector `failing`, HTTP 200 in 0.28 s; without an endpoint `off`. `Telemetry export working` / `failing (logs): check the collector` logged once per process (api, dispatcher, ingestion children, voice). |
| B3 telemetry cannot break a service | PASS | Gauge readers against unreachable Postgres and Redis return nothing; Redis paused for 12 s: health 503, `deadline_sweeper` age 10.7 s, then recovered; suite green. |
| C1 dashboards | PASS | 84 panels, each described; environment selector; generated by `build_dashboards.py`; the three dashboards are provisioned in local Grafana, 0 query errors. |
| C2 local end to end | PASS | See A1, A5, A6. Document trace: api (`document.upload`, S3, SQL) → dispatcher (`outbox.dispatch`) → ingestion (five stages, now with SQL). Live call: one trace, 121 spans across voice and api, 1 link to `call.start`, `voice.startup_s`, `voice.first_audio_s`, outcome, close reason. |
| C3 Alloy → Grafana Cloud | PASS | Committed config with the real credentials, fed by the local stack as `deployment_environment="local-verify"`: 242 spans, 22 log records, 2274 metric points accepted and **sent**; refused 0, send failed 0, queue 0, no error lines. The gateway accepts all three signals with this token (200 / 200 / 204). |
| C4 deployed | PASS | Completed after the merge with a read token: see [alerting.md](alerting.md). Below: the state before. |

Regression: Playwright 17 passed, 2 skipped (they need the nginx load balancer), `live-handoff` not run, 1 timing failure
under memory pressure (105 MB RAM free; the delete request answered 204) that passed 3 of 3 times on its own.

## Deployed services

Verified for the running version (`2ac06c0`):
- GitHub deployment statuses: `api`, `voice`, `ingestion`, `dispatcher`, `alloy` and Vercel all `success` (06:06 UTC).
- `/api/health` ok; two API processes answer.
- The SDK is active in the deployed api: a simulator call started with a known `traceparent` came back with the same
  trace id in the LiveKit dispatch metadata (empty when telemetry is off). Trace
  `118d56bca5240e6ef825ef8920fc5362`, call `641faae9-cbc2-4d19-bd89-dd4c57c3ace8` (hung up before joining).
- The credentials in the Railway block are the ones verified in C3.

**Not verified: that the deployed services' telemetry arrives in Grafana Cloud.** The token has no read scope. The same
identity that writes successfully at the OTLP gateway is refused for reading with `invalid scope requested` (metrics and
traces). No live call was placed on production, because the running version would export its transcript (F1).

To finish C4: merge, then check `telemetry: ok` at `/api/health` and one `Telemetry export working` line in the log of every
service; with a read token (deployment guide §1.5, step 3) look up the trace above, or
`{ resource.deployment.environment = "production" }` in Tempo, and place one call.
