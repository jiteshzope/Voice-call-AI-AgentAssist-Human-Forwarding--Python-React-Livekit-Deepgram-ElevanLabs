# Deployment guide: Railway (backend) and Vercel (frontend) from their dashboards

```
Vercel (React SPA)  ──HTTPS/WSS──►  Railway  api         FastAPI (public domain, 2 uvicorn workers)
                                             voice       LiveKit Agents worker → LiveKit Cloud
                                             ingestion   Celery worker (documents → S3 → embeddings)
                                             dispatcher  outbox → Celery
                                             Redis       presence, pub/sub, Celery broker
                                    Neon Postgres + pgvector · AWS S3 · LiveKit Cloud · Deepgram · ElevenLabs · OpenAI
```

All four backend services are built from the same `backend/Dockerfile`; only the start command differs. Everything
is configured in the dashboards. (Railway's `railway.json` config-as-code is deprecated, so the repository has none.)
Configuration is environment variables only: `secrets.txt` never goes into the image or the repository.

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
   This writes `.deploy/railway-api.env`, `railway-voice.env`, `railway-ingestion.env`, `railway-dispatcher.env`
   and `vercel.env` at the repository root. You paste each file into the matching dashboard below.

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
   database, but it applies future migrations automatically. Then deploy `dispatcher`, `ingestion` and `voice`.
2. Check:
   - `https://<api-domain>/api/health` → `{"status":"ok","database":"ok","redis":"ok",…}`
   - `voice` logs show `registered worker` with `agent_name: egroup-receptionist-prod`
   - `ingestion` logs show `celery@… ready.`; `dispatcher` logs show `Outbox dispatcher started`
3. Copy the api's public URL and regenerate the frontend block with it (the tokens stay the same):
   ```
   uv run python -m app.scripts.deploy_env --vercel-url https://<name>.vercel.app --api-url https://<api-domain>
   ```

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
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION` / `S3_BUCKET_NAME` | ✓ | | ✓ | | from `secrets.txt` |
| `S3_KEY_PREFIX` | ✓ | | ✓ | | `documents/prod/` |
| `LIVEKIT_URL` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | ✓ | ✓ | | | from `secrets.txt` |
| `AGENT_NAME` | ✓ | ✓ | | | `egroup-receptionist-prod` (must match on both) |
| `OPENAI_API_KEY` | ✓ | ✓ | ✓ | | embeddings (api, ingestion), voice LLM |
| `EMBEDDING_PROVIDER` | ✓ | | ✓ | | `openai` (must match between api and ingestion) |
| `LLM_PROVIDER` | ✓ | | | | `openai` (cited answers / rerank) |
| `DEEPGRAM_API_KEY` / `ELEVEN_API_KEY` | | ✓ | | | from `secrets.txt` (`ELEVEN_VOICE_ID` optional) |
| `VOICE_LLM_PROVIDER` / `VOICE_LLM_MODEL` / `VOICE_LLM_REASONING_EFFORT` | | ✓ | | | `openai` / `gpt-5-nano` / `low` |
| `VOICE_IDLE_PROCESSES` | | ✓ | | | `2` prewarmed call processes (more spawn on demand) |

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
| Live call connects, but nobody answers | `AGENT_NAME` differs between api and voice, or `voice` has no `registered worker` log line |
| A caller or receptionist closed their tab, but the call stays active and the receptionist stays busy | The LiveKit webhook (step 1.3) is not configured or rejected: check the api log for `Rejected LiveKit webhook` |
| Agent answers, but bookings/handoff fail | voice → api private call failed: check `INTERNAL_API_BASE_URL`, `INTERNAL_API_TOKEN`, and that the API service is named `api` |
| First call after a voice deploy logs `eot prediction timed out` once | cold turn detector; the turn is still committed and later calls are unaffected |

## Notes
- uvicorn listens on `::` (IPv6 and IPv4), so the private network works in both dual-stack and older IPv6-only
  Railway environments. It runs with `--proxy-headers`, so rate limiting and logs see the real client IP.
- JWTs live in `sessionStorage` (Vercel ↔ Railway is cross-site, so httpOnly cookies would be brittle). Keep
  `ACCESS_TOKEN_TTL_MIN` short.
- Latency: put `voice` close to the LiveKit/OpenAI/ElevenLabs edge you use. The F13 run from India measured a
  3.8–4.4 s median speech-end → reply.
- Measured memory (idle): api ≈270 MB, dispatcher ≈70 MB, ingestion ≈150 MB, voice ≈640 MB. The image is ≈1.2 GB.

## Appendix: preparing a new Neon database
1. Create the Neon project (region close to Railway). Copy the **pooled** connection string (host contains
   `-pooler`) into `secrets.txt` as `POSTGRESS_DB_CONNECTION_STRING= …`.
2. From `backend/`: `uv run python -m app.scripts.neon_setup [--seed]`. It checks that `vector` and `btree_gist` are
   available, runs the migrations over the direct endpoint, optionally seeds the demo data, verifies the indexes and
   tests the pooled connection with both drivers (prints `NEON READY`).
3. Re-run `app.scripts.deploy_env` and paste the new `DATABASE_URL` into api, ingestion and dispatcher.
