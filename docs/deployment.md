# Deployment guide: Railway (backend) and Vercel (frontend) from their dashboards

```
Vercel (React SPA)  ──HTTPS/WSS──►  Railway  api         FastAPI (public domain, 2 uvicorn workers)
                                             voice       LiveKit Agents worker → LiveKit Cloud
                                             ingestion   Celery worker (documents → S3 → embeddings)
                                             dispatcher  outbox → Celery, S3 purge of deleted documents
                                             Redis       presence, pub/sub, Celery broker
                                             alloy       OpenTelemetry collector (+ volume) ──HTTPS──► Grafana Cloud
                                    Neon Postgres + pgvector · AWS S3 · LiveKit Cloud · Deepgram · ElevenLabs · OpenAI
```

The four Python services are built from the same `backend/Dockerfile`; only the start command differs. They send
traces, metrics and logs (OpenTelemetry, OTLP) to the private `alloy` service, which forwards them to Grafana Cloud
(§1.5). Everything is configured in the dashboards. (Railway's `railway.json` config-as-code is deprecated, so the
repository has none.) Configuration is environment variables only: `secrets.txt` never goes into the image or the
repository.

Neon is already prepared (extensions, migrations, demo data) with `app.scripts.neon_setup`; see the appendix for
a new database.

## 0. Prepare on your machine (once)

1. **Push the repository to GitHub.** A private repository is recommended. `secrets.txt` and `.deploy/` are
   gitignored. With the GitHub CLI, from the repository root:
   ```
   gh repo create voice-ai-receptionist --private --source . --push
   ```
2. **Choose the Vercel project name** now, e.g. `voiceai-receptionist`. The frontend will be served at
   `https://<name>.vercel.app` (if Vercel says the name is taken, pick another and use that everywhere below).
3. **Generate the variable blocks** (filled from `secrets.txt`; JWT and internal tokens are generated once):
   ```
   cd backend
   uv run python -m app.scripts.deploy_env --vercel-url https://<name>.vercel.app
   ```
   This writes `.deploy/railway-api.env`, `railway-voice.env`, `railway-ingestion.env`, `railway-dispatcher.env`,
   `railway-alloy.env` and `vercel.env` at the repository root. You paste each file into the matching dashboard
   below. The alloy block needs the Grafana Cloud values from §1.5 in `secrets.txt` first (it prints `fill in: …`
   until they are there; the other services deploy fine without them, they just buffer nothing useful).

## 1. Railway

### 1.1 Project and Redis
1. railway.com → **New Project** → **Empty Project**.
2. **+ Create** → **Database** → **Redis**. Keep the service name **`Redis`**: the variable blocks reference it
   as `${{Redis.REDIS_URL}}`.

### 1.2 The four backend services
Create four services from the same GitHub repository: **+ Create** → **GitHub Repo** → select the repository.
Rename each service (click its name) to **exactly** `api`, `voice`, `ingestion` and `dispatcher`. The voice
block reaches the API at `${{api.RAILWAY_PRIVATE_DOMAIN}}`, so the name `api` matters.

Railway starts a first deployment immediately; it fails until the settings and variables below are in. That is expected.

For **every** service, open it → **Settings**:

| Setting | Value |
|---|---|
| Source → **Root Directory** | `/backend` (the build log then says "Using detected Dockerfile") |
| Build → **Watch Paths** | `/backend/**` (frontend-only commits do not redeploy the backend) |
| Deploy → **Region** | the same for all, closest to Neon (Neon is in AWS eu-central-1, so EU West / Amsterdam) |
| Deploy → **Serverless** (app sleeping) | **off**: a sleeping worker misses calls and jobs |

Then per service:

| Service | Deploy → Custom Start Command | Other settings | Variables (Raw Editor) |
|---|---|---|---|
| `api` | *(leave empty: the Dockerfile's command listens on `$PORT`)* | Deploy → **Pre-deploy Command** `python -m app.scripts.release` · Deploy → **Healthcheck Path** `/api/health` · Networking → **Generate Domain** (see the note below the table) | `.deploy/railway-api.env` |
| `voice` | `python -m app.workers.voice_agent start` | no domain · give it at least **1 GB** memory if your plan has limits (≈640 MB idle; each call adds a process) | `.deploy/railway-voice.env` |
| `ingestion` | `celery -A app.workers.celery_app worker -Q ingestion --concurrency 2 --loglevel INFO` | no domain | `.deploy/railway-ingestion.env` |
| `dispatcher` | `python -m app.workers.dispatcher` | no domain · 1 replica is enough | `.deploy/railway-dispatcher.env` |
| `alloy` | *(leave empty: the image's entrypoint)* | Source → **Root Directory** `/infra/alloy`, Watch Paths `/infra/alloy/**` · no domain · **Volume** mounted at `/var/lib/alloy` (Settings → Volumes, 1 GB is plenty) · exactly 1 replica (Railway forbids replicas on a service with a volume) | `.deploy/railway-alloy.env` |

The name `alloy` matters too: the other services send telemetry to `http://${{alloy.RAILWAY_PRIVATE_DOMAIN}}:4318`.

To paste variables: service → **Variables** → **Raw Editor** → paste the whole file → **Update Variables**.
Railway collects changes as staged changes; click **Deploy** (top of the canvas) to apply them.

**The api domain and its port.** Railway asks for a port only when it cannot detect one. Normally it reads the port
the running app listens on (8000, from `PORT=8000`) and sets it without asking, so a missing port box is expected.
Afterwards, check the domain under Settings → Networking → Public Networking: it should show port **8000**. If it
shows another port or none (for example, because the domain was generated before the first successful deploy),
click the edit (pencil) icon next to the domain and enter `8000`.

### 1.3 LiveKit webhooks (required for dropped-participant handling)
The API learns that a caller, receptionist or the AI agent dropped out of a room from LiveKit's webhooks. Without
them a call whose participant vanishes after the handoff stays "active" until the stale-call reaper ends it (4 h).

1. LiveKit Cloud → your project → **Settings** → **Webhooks** → **Create new webhook**.
2. URL: `https://<api-domain>/webhooks/livekit`. Signing key: the same API key the backend uses (`LIVEKIT_API_KEY`).
3. Events: at least `participant_joined`, `participant_left`, `room_finished` (others are ignored).
4. Use the dashboard's **Send test event**: the api logs `Rejected LiveKit webhook` if the key does not match, or
   `LiveKit <event> in <room>: ignored: not a call room` when it is verified correctly.

Local development: expose the API with a tunnel (e.g. `ngrok http 8000`) and register that URL, or skip it; the
voice job still ends the call when the caller leaves during the AI phase, and the reaper covers the rest.

### 1.4 Deploy and check
1. Deploy `api` first. Its pre-deploy step runs `alembic upgrade head`; this does nothing on the prepared Neon
   database, but it applies future migrations automatically. Then deploy `dispatcher`, `ingestion`, `voice` and
   `alloy`.
2. Check:
   - `https://<api-domain>/api/health` → `{"status":"ok","database":"ok","redis":"ok",…}`
   - `voice` logs show `registered worker` with `agent_name: egroup-receptionist-prod`
   - `ingestion` logs show `celery@… ready.`; `dispatcher` logs show `Outbox dispatcher started`
   - every Python service logs `Telemetry enabled: voiceai-<service> -> http://alloy.railway.internal:4318` and, a few
     seconds later, `Telemetry export working`; the api also reports it as `"telemetry":"ok"` in `/api/health`
     (`starting` before the first export, `failing` when Alloy does not accept it, `off` without the variable; it never
     changes the status code)
   - `alloy` logs show `Starting HTTP server … endpoint=[::]:4318` and no `Exporting failed` lines (one at start-up
     while the private network comes up is harmless; it retries)
3. Copy the api's public URL and regenerate the frontend block with it (the tokens stay the same):
   ```
   uv run python -m app.scripts.deploy_env --vercel-url https://<name>.vercel.app --api-url https://<api-domain>
   ```

### 1.5 Telemetry: Alloy → Grafana Cloud (keys to obtain)
The Python services never hold Grafana credentials. They send OTLP over Railway's private network to `alloy`
(`infra/alloy/config.alloy`), which strips anything that looks like personal or secret data, batches, and forwards
to Grafana Cloud with basic auth. Pending exports wait in a file-backed queue on the volume, so a Grafana Cloud
outage of up to an hour (`RETRY_MAX_ELAPSED`) or an Alloy restart loses nothing already accepted.

1. **Grafana Cloud account and stack.** grafana.com → *Create free account* → create a stack (pick the region closest
   to Railway, e.g. EU). The free tier (10k metric series, 50 GB logs, 50 GB traces per month) is far more than this
   project produces.
2. **OTLP endpoint and instance id.** In the Grafana Cloud portal (grafana.com → *My Account*) open your stack →
   on the **OpenTelemetry** tile click **Configure** (equivalently, in Grafana: *Connections → Add new connection →
   OpenTelemetry (OTLP)*). The page shows:
   - `OTEL_EXPORTER_OTLP_ENDPOINT`, of the form `https://otlp-gateway-<region>.grafana.net/otlp` → `secrets.txt`
     key `GRAFANA_CLOUD_OTLP_ENDPOINT`
   - the **Instance ID** (a number, the basic-auth username) → `GRAFANA_CLOUD_INSTANCE_ID`
3. **Access policy token** (the basic-auth password). Either click **Generate now** on that same page, or create it
   by hand: portal → *Security → Access Policies → Create access policy* → realm: your stack, scopes
   **metrics:write, logs:write, traces:write** → *Create* → *Add token* → name it `railway-alloy`, no expiry (or a
   long one you will rotate) → copy the token once → `GRAFANA_CLOUD_API_TOKEN`. Write scopes only: this token can
   push data, never read it.
   To *query* the stack from outside Grafana (scripts, verification), create a **second** access policy with
   metrics:read, logs:read, traces:read and keep its token off Railway. Queries also need each data source's URL and user
   id: portal → your stack → *Details* on the Prometheus, Loki and Tempo tiles.
4. Re-run `app.scripts.deploy_env` (step 0.3) and paste `.deploy/railway-alloy.env` into the `alloy` service's
   variables. The four Python services' blocks already contain `OTEL_EXPORTER_OTLP_ENDPOINT` and
   `DEPLOYMENT_ENVIRONMENT=production`.
5. **Dashboards.** In your Grafana Cloud stack: *Dashboards → New → Import → Upload JSON file* for each file in
   `infra/grafana/dashboards/cloud/` and pick the stack's Prometheus, Loki and Tempo data sources when asked
   (`grafanacloud-<stack>-prom`, `-logs`, `-traces`). Re-import them (overwrite) after they change in the repository.
   The *Environment* selector at the top separates production from other data sent to the same stack. The dependency
   panels need span metrics, which Grafana Cloud
   generates from traces only when told to (admin): *Application Observability → Configuration → System* → enable metrics
   generation; then *Observability → Configuration → Traces metrics generation → Filter rules* → add the span kind
   `CLIENT`, because by default only `SERVER` and `CONSUMER` spans count and Postgres/Redis calls are client spans. The
   generated series count towards the active-series limit. No alert depends on them.
6. **Check.** Grafana → Explore → Tempo → `{ resource.service.namespace = "voiceai" }` lists traces; Loki →
   `{service_namespace="voiceai"}`; Prometheus → `voiceai_calls_started_total`. Start a simulated call and upload a
   document: the two dashboards fill within a minute.

7. **Alerts.** Eight rules that e-mail when callers, receptionists or owners are affected, as code in
   `infra/grafana/alerts.py`. In Grafana: *Administration → Users and access → Service accounts → Add* (role **Editor**) →
   *Add token*; put `GRAFANA_URL` (the stack's https address) and `GRAFANA_SERVICE_ACCOUNT_TOKEN` into `secrets.txt` (never
   on Railway), then:
   ```
   python infra/grafana/alerts.py apply --email you@example.com   # again without --email after changing a rule
   python infra/grafana/alerts.py status
   ```
   It creates the folder *Voice AI alerts* and the contact point *Voice AI e-mail* and leaves notification policies and
   everything else alone. Pause or silence a rule in Grafana (*Alerting → Alert rules*); the next `apply` overwrites edits
   to these eight rules. An ordinary call e-mails nobody.

Rotating the token later: create a new token (step 3), update `GRAFANA_CLOUD_API_TOKEN` on `alloy`, redeploy, then
delete the old token in the portal. A wrong or expired token shows up in the alloy logs as `Exporting failed …
401` and in the *Service health* dashboard's "Alloy export queue" panel (queue grows, then `send_failed` counts).

What never reaches Grafana: phone numbers, transcripts, audio, document text, tokens, auth headers, WebSocket
tickets. The services drop them at the source (`backend/app/telemetry/redaction.py` removes attributes and scrubs free
text such as database errors; LiveKit's spans run with `allow_pii=False` and its conversation log never sees our logger
provider) and Alloy deletes the same attribute families once more.

## 2. Vercel
1. vercel.com → **Add New…** → **Project** → import the same GitHub repository.
2. **Project Name**: the name chosen in step 0.2.
3. **Root Directory**: **Edit** → `frontend`. The Framework Preset becomes **Vite**; leave the build settings as they
   are (`frontend/vercel.json` sets `npm run build` → `dist`, the SPA rewrite and security headers). Node.js 22
   comes from `package.json` (`engines.node`).
4. **Environment Variables**: paste the contents of `.deploy/vercel.env` (Vercel splits a pasted `.env` block
   into the three variables): `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`, `VITE_DEMO_PREFILL=false`.
5. **Deploy**. When it finishes, open the production URL.
6. If the production URL is not exactly `https://<name>.vercel.app`, set the api's `CORS_ORIGINS` on Railway to the
   real origin (no trailing slash) and deploy the api again.

`VITE_*` values are baked in at build time. After changing them in Vercel, redeploy (Deployments → ⋯ →
**Redeploy**). Preview deployments get other URLs that the API's CORS does not allow, so test against production.

## 3. Smoke test
1. `GET https://<api-domain>/api/health` a few times: `process_id` changes between the two workers.
2. Open the Vercel URL: the call simulator lists the seeded lines.
3. Admin login → create a receptionist. Business login → upload a small `.md` file → status turns **Ready**
   without a reload (dispatcher + ingestion + WebSocket relay working).
4. Receptionist login in a second browser → indicator **Online**.
5. Simulator → **Talk to us on live call** → German greeting → say "I'd like to talk to a person, I speak
   English" → the receptionist is rung → accept → talk.

## 4. Before sharing the URL
- **Replace the demo passwords.** Neon contains the seeded accounts, and their passwords are in the repository
  (`frontend/.env.development`). From `backend/`, for each account you keep:
  ```
  uv run python -m app.scripts.set_password admin@egroup.demo --neon
  ```
  It prompts for the new password (≥ 8 characters with a letter and a digit) and signs that user out everywhere.
  Accounts: `admin@egroup.demo`, `owner@mueller-haustechnik.demo`, `anna.schmidt@egroup.demo`,
  `ravi.kumar@egroup.demo`, `lukas.weber@egroup.demo`, `sofia.garcia@egroup.demo`. Receptionists can also change
  their own password in the app.
- **S3**: the IAM user still needs `s3:DeleteObject` on `documents/*` (used to remove an uploaded file when
  the database write fails). Production files go under `documents/prod/`.
- **Local development and production share the LiveKit project.** Production uses the agent name
  `egroup-receptionist-prod`, so a voice worker running on your laptop (`egroup-receptionist`) never picks up a
  production call, and the other way round.

## Variables reference
`app.scripts.deploy_env` generates these; the table shows which service gets what. Each service gets only what it
uses. Only the api checks `JWT_SECRET` and `CORS_ORIGINS`; the voice worker checks `INTERNAL_API_TOKEN`.

| Variable | api | voice | ingestion | dispatcher | Value |
|---|:-:|:-:|:-:|:-:|---|
| `DATABASE_URL` | ✓ | | ✓ | ✓ | Neon **pooled** URL (`-pooler` host) |
| `DB_POOLER_MODE` | ✓ | | ✓ | ✓ | `transaction` (required with the Neon pooler) |
| `REDIS_URL` | ✓ | ✓ | ✓ | ✓ | `${{Redis.REDIS_URL}}` |
| `PORT` | ✓ | | | | `8000` (same as the domain's target port) |
| `WEB_CONCURRENCY` | ✓ | | | | `2` uvicorn workers |
| `JWT_SECRET` | ✓ | | | | generated, 64 hex characters |
| `INTERNAL_API_TOKEN` | ✓ | ✓ | | | generated, same value on both |
| `INTERNAL_API_BASE_URL` | | ✓ | | | `http://${{api.RAILWAY_PRIVATE_DOMAIN}}:8000` (private network) |
| `CORS_ORIGINS` | ✓ | | | | `https://<name>.vercel.app` (comma-separated list, never `*`) |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION` / `S3_BUCKET_NAME` | ✓ | | ✓ | ✓ | from `secrets.txt` (dispatcher: deletes the files of removed documents) |
| `S3_KEY_PREFIX` | ✓ | | ✓ | ✓ | `documents/prod/` |
| `LIVEKIT_URL` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | ✓ | ✓ | | | from `secrets.txt` |
| `AGENT_NAME` | ✓ | ✓ | | | `egroup-receptionist-prod` (must match on both) |
| `OPENAI_API_KEY` | ✓ | ✓ | ✓ | | embeddings (api, ingestion), voice LLM |
| `EMBEDDING_PROVIDER` | ✓ | | ✓ | | `openai` (must match between api and ingestion) |
| `LLM_PROVIDER` | ✓ | | | | `openai` (cited answers / rerank) |
| `DEEPGRAM_API_KEY` / `ELEVEN_API_KEY` | | ✓ | | | from `secrets.txt` (`ELEVEN_VOICE_ID` optional) |
| `VOICE_LLM_PROVIDER` / `VOICE_LLM_MODEL` / `VOICE_LLM_REASONING_EFFORT` | | ✓ | | | `openai` / `gpt-5-nano` / `low` |
| `VOICE_IDLE_PROCESSES` | | ✓ | | | `2` prewarmed call processes (more spawn on demand) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | ✓ | ✓ | ✓ | ✓ | `http://${{alloy.RAILWAY_PRIVATE_DOMAIN}}:4318` (unset = telemetry off) |
| `DEPLOYMENT_ENVIRONMENT` | ✓ | ✓ | ✓ | ✓ | `production` (resource attribute / Grafana label) |

The `alloy` service (`.deploy/railway-alloy.env`): `GRAFANA_CLOUD_OTLP_ENDPOINT`, `GRAFANA_CLOUD_INSTANCE_ID`,
`GRAFANA_CLOUD_API_TOKEN` (§1.5), `ALLOY_QUEUE_DIR=/var/lib/alloy/queue`, `ALLOY_MEMORY_LIMIT_MIB=400`; optional
`RETRY_MAX_ELAPSED` (`1h`). Optional on the Python services: `OTEL_TRACES_SAMPLER_ARG` (`1.0`, ratio of root
traces kept), `OTEL_METRIC_EXPORT_INTERVAL_S` (`15`), `OTEL_SERVICE_NAME` (overrides `voiceai-<service>`).

`APP_ENV=production` is the image default. Optional: `HANDOFF_OFFER_TIMEOUT_S` (20), `HANDOFF_JOIN_TIMEOUT_S` (45),
`PARTICIPANT_REJOIN_GRACE_S` (20), `CALL_MAX_DURATION_S` (14400), `CALL_START_LIMIT_PER_IP_PER_MINUTE` (10),
`CALL_START_LIMIT_GLOBAL_PER_MINUTE` (60), `MAX_UPLOAD_MB` (10), `ACCESS_TOKEN_TTL_MIN` (480).

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| api crashes with "Refusing to start with insecure production settings" | `JWT_SECRET`, `INTERNAL_API_TOKEN` or `CORS_ORIGINS` missing or unsafe on that service |
| api deploy fails the healthcheck | `PORT=8000` missing from the api's variables (the healthcheck uses `PORT`) |
| api is Active, but its URL shows "Application failed to respond" (502) | The domain's target port is not 8000: edit it with the pencil icon next to the domain |
| Browser console shows CORS errors | `CORS_ORIGINS` must equal the Vercel origin exactly (scheme, no trailing slash) |
| Pages load, but realtime status never updates | `VITE_WS_BASE_URL` must be `wss://<api-domain>`; redeploy Vercel after changing it |
| Upload stays at "uploaded" | `dispatcher` or `ingestion` is not running, or the services use different Redis instances |
| Deleted documents' files stay in S3, dispatcher logs `Dispatch of outbox … failed` | the dispatcher lacks the `AWS_*` / `S3_BUCKET_NAME` variables |
| Live call connects, but nobody answers | `AGENT_NAME` differs between api and voice, or `voice` has no `registered worker` log line |
| A caller or receptionist closed their tab, but the call stays active and the receptionist stays busy | The LiveKit webhook (step 1.3) is not configured or rejected: check the api log for `Rejected LiveKit webhook` |
| Agent answers, but bookings/handoff fail | voice → api private call failed: check `INTERNAL_API_BASE_URL`, `INTERNAL_API_TOKEN`, and that the API service is named `api` |
| First call after a voice deploy logs `eot prediction timed out` once | cold turn detector; the turn is still committed and later calls are unaffected |
| `/api/health` says `telemetry: failing`, or a service logs `Telemetry export failing` | that process cannot reach Alloy: is the service named `alloy`, deployed and not sleeping? (The app keeps working.) |
| A service logs `Telemetry disabled` | `OTEL_EXPORTER_OTLP_ENDPOINT` missing from that service's variables |
| Nothing arrives in Grafana Cloud, alloy logs `Exporting failed … 401` | wrong `GRAFANA_CLOUD_INSTANCE_ID` / `GRAFANA_CLOUD_API_TOKEN`, or the token lacks the write scopes (§1.5) |
| alloy logs `Exporting failed … no such host` / `connection refused` | `GRAFANA_CLOUD_OTLP_ENDPOINT` wrong; it must end in `/otlp` and start with `https://otlp-gateway-` |
| Python logs `Failed to export … alloy.railway.internal` | the collector service is not named `alloy`, is not deployed, or sleeps (Serverless must be off) |
| Metrics appear, traces do not (or the reverse) | the token has only some of metrics:write / logs:write / traces:write |

## Notes
- uvicorn listens on `::` (IPv6 and IPv4), so the private network works in both dual-stack and older IPv6-only
  Railway environments. It runs with `--proxy-headers`, so rate limiting and logs see the real client IP.
- JWTs live in `sessionStorage` (Vercel ↔ Railway is cross-site, so httpOnly cookies would be brittle). Keep
  `ACCESS_TOKEN_TTL_MIN` short.
- Latency: put `voice` close to the LiveKit/OpenAI/ElevenLabs edge you use. The F13 run from India measured a
  3.8–4.4 s median speech-end → reply.
- Measured memory (idle): api ≈270 MB, dispatcher ≈70 MB, ingestion ≈150 MB, voice ≈640 MB. The image is ≈1.2 GB.
  Alloy idles around 150 MB and is capped at `ALLOY_MEMORY_LIMIT_MIB` for buffered telemetry.
- Telemetry identity: `service.instance.id` is `<replica>:<pid>:<random>`, so each uvicorn worker, Celery child and LiveKit
  job process reports its own series. Voice job processes are per call, so the metric series count grows with the
  number of calls (they stop being "active" a few minutes after the call); fine at this project's scale, and
  something to aggregate in Alloy before it matters.

## Appendix: preparing a new Neon database
1. Create the Neon project (region close to Railway). Copy the **pooled** connection string (host contains
   `-pooler`) into `secrets.txt` as `POSTGRESS_DB_CONNECTION_STRING= …`.
2. From `backend/`: `uv run python -m app.scripts.neon_setup [--seed]`. It checks that `vector` and `btree_gist` are
   available, runs the migrations over the direct endpoint, optionally seeds the demo data, verifies the indexes and
   tests the pooled connection with both drivers (prints `NEON READY`).
3. Re-run `app.scripts.deploy_env` and paste the new `DATABASE_URL` into api, ingestion and dispatcher.
