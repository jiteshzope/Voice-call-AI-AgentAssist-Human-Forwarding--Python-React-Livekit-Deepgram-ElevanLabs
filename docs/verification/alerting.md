# Verification: alert rules (infra/grafana/alerts.py)

Run on 2026-12-01. Eight rules, installed in Grafana Cloud (folder *Voice AI alerts*, contact point *Voice AI e-mail*,
service account with role Editor). Rules name their contact point; notification policies were not touched.

| Rule | Severity | Fires when |
|---|---|---|
| A service is down or not reporting | critical | no telemetry from api, voice, dispatcher or ingestion for 5 min (+ 2 min) |
| A caller is waiting and no AI answers | critical | a call stays `initiated` for 2 min |
| A voice session failed | critical | job startup/control failure, session closed on an error, unrecoverable STT / LLM / TTS error |
| Calls cannot start | critical | LiveKit not configured, Redis unavailable, unexpected error (not: unknown number, rate limit) |
| The API returns server errors | critical | any 5xx, by route |
| A background loop has stopped working | critical | no success for 60 s (fast loops) or 5 min (slow loops), + 1 min |
| Documents are not being processed | critical | outbox waiting > 5 min, Celery queue not drained for 10 min, rows given up, ingestion failed / crashed / stuck |
| Errors in the logs | warning | ERROR/FATAL lines not covered by the 5xx rule |

## Evidence

- **Silent when healthy, loud on failure** (local Grafana 13.3, synthetic services, about 18 min): 3.5 min of healthy traffic
  including harmless look-alikes (unknown number, rate limit, recoverable TTS error, 404) fired nothing; every failure fired
  its own rule with a readable message, including voice processes that live for a single event and first-ever counter
  values; `Unhandled error` log lines did not duplicate the 5xx rule; all resolved on their own; a stopped service was
  reported. A second `apply` only updates.
- **Production data**: every expression evaluated against Grafana Cloud before installing: no query errors, no hits; at a time
  before the metric existed the service rule returned all four services.
- **Delivery**: a temporary, labelled test rule reached the contact point in 86 s, `lastNotifyAttemptError` empty; removed
  afterwards. All eight rules `ok` on Grafana Cloud.
- **Found by a real production call**: LiveKit's native library logs `publisher data channel '…' closed unexpectedly` six
  times at ERROR whenever a room closes, which fired the log rule (one real e-mail). That message, and only that, is
  excluded; same minute re-evaluated: old expression 6, new expression none; a genuine error from the self-test is still
  found. After a second ordinary call nothing fired in 16 checks over 4 minutes.
- Tests: `tests/unit/test_alert_rules.py` (metrics, loops and services named by the rules exist; selectors limited to one
  environment; no `increase`/`rate`; no address or stack URL in the public repository).

## Deployed telemetry (closes AC-C4 of the telemetry audit)

Version `a52b90e`, read back from Grafana Cloud:
- api, voice, dispatcher and ingestion deliver metrics, traces and logs (`telemetry: ok`); the probe trace of the morning
  (`118d56bc…`) is there with its 8 spans. Alloy: queue 0, no failed sends.
- Live calls `17c3cab5…` and a second one: one trace across voice and api, linked to `call.start`; `voice.first_audio_s` 2.0 and
  1.6, outcome, close reason; LLM token usage present, input and output as separate series (1418 / 352); LiveKit webhooks
  recorded; no per-call metric labels.
- **Conversation text in exported traces and logs: none.** Over the 24 h before, 0 `chat_history` records: no call had run on
  production while the leak (F1) was deployed, so no transcript ever reached Grafana Cloud. E-mail addresses, phone numbers
  and query strings in production logs: none.
- Not available: span metrics (`traces_spanmetrics_*`). Enable Tempo's metrics generator (deployment guide §1.5, step 5) or the
  two dependency panels stay empty. No alert depends on them.
