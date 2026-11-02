# Deployment guide — Neon (Postgres + pgvector), Railway (backend), Vercel (frontend)

```
Vercel (React SPA)  ──HTTPS/WSS──►  Railway: api (FastAPI, N replicas × WEB_CONCURRENCY workers)
                                         │  Redis (Railway plugin): presence, pub/sub, Celery broker
                                         ├─ voice      (LiveKit Agents worker → LiveKit Cloud)
                                         ├─ ingestion  (Celery worker)
                                         └─ dispatcher (outbox → Celery)
                                    Neon Postgres + pgvector · AWS S3 · LiveKit Cloud · Deepgram · ElevenLabs · OpenAI
```

All four backend services use the same Docker image (`backend/Dockerfile`); only the start command differs.
Configuration is environment variables only — `secrets.txt` is a local-development convenience and is never copied
into the image.

## 1. Neon
1. Create a project (choose the region closest to your Railway region, e.g. AWS eu-central-1).
2. In the SQL editor run once:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   CREATE EXTENSION IF NOT EXISTS btree_gist;
   ```
   (The first migration also runs these; doing it up front avoids permission surprises.)
3. Copy the **pooled** connection string (host contains `-pooler`), e.g.
   `postgresql://user:pass@ep-xyz-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require`.
   Use it as `DATABASE_URL` and set `DB_POOLER_MODE=transaction` (disables asyncpg statement caching and psycopg
   server-side prepared statements, which PgBouncer's transaction mode cannot support). With a direct (non-pooled)
   URL use `DB_POOLER_MODE=session`.
4. One-command preparation from your machine: put the pooled URL in `secrets.txt` as
   `POSTGRESS_DB_CONNECTION_STRING= …` (or set `NEON_DATABASE_URL`) and run
   `uv run python -m app.scripts.neon_setup [--seed]` in `backend/`. It checks the extensions are available, runs the
   migrations over the **direct** endpoint (the `-pooler` host swapped for the direct one), optionally seeds the demo
   data, verifies the HNSW/full-text indexes and tests the pooled connection with both drivers. Railway's pre-deploy
   `python -m app.scripts.release` then only applies future migrations.

## 2. AWS S3
- Bucket in your region; keep "Block all public access" ON (downloads use short-lived presigned URLs).
- IAM user policy for prefix `documents/*` must allow **`s3:PutObject`, `s3:GetObject` and `s3:DeleteObject`**
  (DeleteObject is used to remove an uploaded file if the database write fails; it is currently missing on the
  development user — see docs/verification/F05.md).
- `S3_KEY_PREFIX=documents/` (default) keeps keys inside that prefix.

## 3. Railway
1. New project → **Add Redis** (plugin). Note its `REDIS_URL`.
2. Create four services from this GitHub repository, each with **Root Directory = `/backend`** and
   **Config-as-code path** set to:

   | Service | Config file | Notes |
   |---|---|---|
   | `api` | `/backend/railway/api.json` | Public domain; pre-deploy runs `python -m app.scripts.release` (migrations) |
   | `voice` | `/backend/railway/voice.json` | No public port; scale replicas for concurrent calls |
   | `ingestion` | `/backend/railway/ingestion.json` | No public port |
   | `dispatcher` | `/backend/railway/dispatcher.json` | No public port; 1 replica is enough (more are safe) |

3. Set shared variables (Railway "Shared Variables", referenced by every service) and the per-service ones below.
4. Deploy `api` first (its pre-deploy step migrates the database), then the workers.
5. Optional demo data: set `SEED_DEMO_DATA=true` on `api` for one deploy (idempotent), then remove it.
6. Memory measured with the image running locally (idle): `api` ~270 MB (2 workers), `dispatcher` ~70 MB,
   `ingestion` ~150 MB (concurrency 2), `voice` ~640 MB with 2 prewarmed processes. Give `voice` at least 1 GB
   per replica (each active call adds its own process). The image is ~1.2 GB uncompressed.
7. The first call after a `voice` deploy may log `eot prediction timed out` once (cold turn detector); the turn is
   still committed, and later calls are unaffected.

### Environment variables

| Variable | api | voice | ingestion | dispatcher | Example / notes |
|---|:-:|:-:|:-:|:-:|---|
| `APP_ENV` | ✓ | ✓ | ✓ | ✓ | `production` (default in the image) — enables the startup safety checks |
| `DATABASE_URL` | ✓ | | ✓ | ✓ | Neon pooled URL (see above) |
| `DB_POOLER_MODE` | ✓ | | ✓ | ✓ | `transaction` with the Neon pooler |
| `REDIS_URL` | ✓ | ✓ | ✓ | ✓ | `${{Redis.REDIS_URL}}` |
| `JWT_SECRET` | ✓ | | | | ≥ 32 random chars (`openssl rand -hex 32`) — startup fails otherwise |
| `INTERNAL_API_TOKEN` | ✓ | ✓ | | | ≥ 24 random chars, same value on api and voice |
| `INTERNAL_API_BASE_URL` | | ✓ | | | `http://api.railway.internal:${{api.PORT}}` (private network) or the public URL |
| `CORS_ORIGINS` | ✓ | | | | `https://your-app.vercel.app` (comma-separated, never `*`) |
| `WEB_CONCURRENCY` | ✓ | | | | `2` (uvicorn workers per replica; cross-process routing is handled via Redis) |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | ✓ | | ✓ | | IAM user above |
| `AWS_REGION` / `S3_BUCKET_NAME` | ✓ | | ✓ | | e.g. `ap-south-1` / `aws-s3-voice-ai-project-docs-bucket` |
| `S3_KEY_PREFIX` | ✓ | | ✓ | | `documents/` |
| `MAX_UPLOAD_MB` | ✓ | | | | `10` |
| `LIVEKIT_URL` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | ✓ | ✓ | | | LiveKit Cloud project settings |
| `AGENT_NAME` | ✓ | ✓ | | | `egroup-receptionist` (must match on both) |
| `DEEPGRAM_API_KEY` | | ✓ | | | |
| `ELEVEN_API_KEY` / `ELEVEN_VOICE_ID` | | ✓ | | | voice id optional (plugin default) |
| `OPENAI_API_KEY` | ✓ | ✓ | ✓ | | embeddings (api + ingestion), LLM (voice, api answers) |
| `LLM_PROVIDER` | ✓ | | | | `openai` (answers/rerank) or `mock` |
| `EMBEDDING_PROVIDER` | ✓ | | ✓ | | `openai` — must match between api and ingestion |
| `VOICE_LLM_PROVIDER` / `VOICE_LLM_MODEL` | | ✓ | | | `openai` / `gpt-5-nano` |
| `VOICE_LLM_REASONING_EFFORT` | | ✓ | | | `low` (see F13 for the latency/accuracy trade-off) |
| `VOICE_IDLE_PROCESSES` | | ✓ | | | `2` (default) prewarmed call processes per replica; LiveKit's own default is one per visible CPU, which on a large host can exhaust memory. Busy workers spawn more on demand |
| `HANDOFF_OFFER_TIMEOUT_S` | ✓ | | | | `20` |
| `SEED_DEMO_DATA` | ✓ | | | | `true` only for a demo deploy |

## 4. Vercel
1. Import the repository, **Root Directory = `frontend`** (framework Vite; `vercel.json` adds the SPA rewrite and
   security headers).
2. Environment variables (Production):
   - `VITE_API_BASE_URL=https://<api-domain>`
   - `VITE_WS_BASE_URL=wss://<api-domain>`
   - `VITE_DEMO_PREFILL=false` (demo credentials live only in `.env.development`, which production builds never load)
3. Add the Vercel domain to the API's `CORS_ORIGINS` and redeploy `api`.

## 5. Smoke test after deploying
1. `GET https://<api-domain>/api/health` → `{"status":"ok","database":"ok","redis":"ok"}` (call it a few times: the
   `process_id` changes between workers/replicas).
2. Open the Vercel URL → the call simulator lists the seeded lines (if demo data was seeded).
3. Admin login → create a receptionist; Business login → upload a small `.md` file → status turns **Ready** without
   reload (dispatcher + ingestion + WebSocket relay working).
4. Receptionist login in a second browser → indicator **Online**.
5. Simulator → "Talk to us on live call" → hear the German greeting (voice worker connected to LiveKit) → say "I'd
   like to talk to a person, I speak English" → the receptionist is rung → accept → talk.
6. Check Railway logs of `voice` for `registered worker agent_name=egroup-receptionist`.

## Production notes
- Rate limiting and logging use the client IP; uvicorn runs with `--proxy-headers --forwarded-allow-ips='*'` behind
  Railway's proxy.
- JWTs are kept in `sessionStorage` (cross-site Vercel ↔ Railway makes httpOnly cookies brittle); keep the token
  lifetime short (`ACCESS_TOKEN_TTL_MIN`, default 480) and consider a shared parent domain + cookies later.
- Latency: put `voice` in the region closest to OpenAI/ElevenLabs/LiveKit edge you use (EU/US) — the F13 run from
  India measured a 3.8–4.4 s median speech-end → reply time.
