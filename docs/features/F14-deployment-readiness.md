# F14 — Deployment readiness (Vercel, Railway, Neon)

## Goal
Everything needed so the user can deploy: React to Vercel, FastAPI + voice worker + Celery worker + dispatcher (+
Redis) to Railway, Postgres + pgvector to Neon — configured only through environment variables, with production-safe
defaults.

## Scope
**In:** backend Dockerfile (one image, four start commands), Railway config notes, Vercel SPA config, Neon connection
handling, production settings guards, migration-on-release, deployment guide with env var tables, CORS/WS URL
configuration, health checks.
**Out:** actually deploying (user will do it), custom domains, real telephony.

## Specification
- `backend/Dockerfile` (python:3.12-slim, uv, non-root user); commands:
  API `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers ${WEB_CONCURRENCY:-2}`,
  voice `python -m app.workers.voice_agent start`, ingestion `celery -A app.workers.celery_app worker -Q ingestion
  --concurrency 2`, dispatcher `python -m app.workers.dispatcher`; release `alembic upgrade head && python -m
  app.scripts.seed` (seed optional via `SEED_DEMO_DATA`).
- Settings: when `APP_ENV=production` startup fails if `JWT_SECRET` is default/shorter than 32 chars,
  `INTERNAL_API_TOKEN` is default, or `CORS_ORIGINS` contains `*`. Neon URLs with `sslmode=require` work for both
  drivers; `DB_POOLER_MODE=transaction` disables asyncpg prepared-statement caches.
- `frontend/vercel.json` rewrites all routes to `index.html`; `VITE_API_BASE_URL`, `VITE_WS_BASE_URL`,
  `VITE_DEMO_PREFILL=false` documented.
- `docs/deployment.md`: step-by-step for Neon (enable `vector`, `btree_gist`), Railway services + Redis plugin,
  Vercel project, env var matrix per service, smoke-test checklist.

## Acceptance criteria
- AC-14.1 `docker build` of the backend image succeeds; the container starts the API with environment variables only
  (no `secrets.txt`) and `/api/health` returns 200 against the local Postgres/Redis.
- AC-14.2 The same image starts the dispatcher, Celery worker and voice worker commands without import errors.
- AC-14.3 `npm run build` with `VITE_DEMO_PREFILL=false` succeeds and the built bundle contains none of the demo
  passwords.
- AC-14.4 With `APP_ENV=production` and an insecure `JWT_SECRET`/`INTERNAL_API_TOKEN`/`CORS_ORIGINS=*`, the API refuses
  to start with a clear error.
- AC-14.5 A Neon-style URL (`postgresql://u:p@host/db?sslmode=require`) is converted correctly for asyncpg and psycopg
  (unit tests), and transaction-pooler mode disables prepared statement caching.
- AC-14.6 `docs/deployment.md` lists every environment variable per service and the deployment + smoke-test steps.
