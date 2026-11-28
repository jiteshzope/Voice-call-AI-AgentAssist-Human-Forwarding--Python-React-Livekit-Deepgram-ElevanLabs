# Verification: hardening pass (2026-11-28)

Plan and item list: `docs/plan/hardening-audit.md` (every item ticked or declined with a reason).

| Check | Result |
|---|---|
| `ruff check app tests` | clean |
| Backend `pytest` (default selection, real Postgres + Redis, moto S3) | 254 passed, 7 deselected (live/paid markers) |
| New tests | `tests/integration/test_call_hardening.py` (12), `tests/api/test_webhooks.py` (7), `tests/unit/test_api_client_retry.py` (4), dispatcher housekeeping + redelivery guard (3), realtime TTL re-arm (1), parallel login lockout (1) |
| Frontend `tsc --noEmit`, `vitest run` | clean, 18 passed |
| Playwright e2e against `devstack --e2e` (two API processes, dispatcher, Celery) | 18 passed, 4 skipped (voice / load-balancer variants) |
| Playwright `live-handoff.spec.ts` with `devstack --e2e --voice` (real LiveKit, Deepgram, ElevenLabs; scripted LLM) | 2 passed: accept → AI context → live audio → booking → end; decline → next receptionist |
| Stack log during the live run | no errors or tracebacks from the api or voice processes |
| Neon | `app.scripts.neon_setup` → schema revision 0007, `NEON READY` |

Not verified here: LiveKit webhook delivery from LiveKit Cloud to a running deployment (needs a public URL; the
endpoint is covered by signed-event tests), and the Celery broker settings under a real broker outage.

Environment note: enabling virtualization made Windows/Hyper-V reserve TCP 56290–56389, so the local Redis
host port moved from 56379 to 46379 (`docker-compose.yml`, settings defaults, test and devstack env).
