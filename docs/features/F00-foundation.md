# F00 — Foundation

## Goal
A runnable skeleton: infrastructure containers, backend and frontend projects, configuration loading from
`secrets.txt`, a health endpoint, database migrations baseline, and all test harnesses wired so later features only add
code.

## Scope
**In:** repo layout, `docker-compose.yml` (pgvector Postgres, Redis, optional nginx LB profile), backend project (uv,
FastAPI app factory, settings, async DB engine, Redis client, Alembic with extensions), `/api/health`, frontend project
(Vite + React + TS, router, layout with navigation), pytest/vitest/Playwright configs, dev scripts, README quick start.
**Out:** any domain model (F01+).

## Specification
- Layout: `backend/` (`app/`, `alembic/`, `tests/`), `frontend/` (`src/`, `e2e/`), `docs/`, `infra/` (nginx conf),
  `scripts/` (PowerShell + bash helpers).
- Settings (`app/config.py`, pydantic-settings): environment variables override `secrets.txt` (KEY= value lines,
  whitespace trimmed, `#` comments ignored). Aliases: `DEEPGRAM_API_KEY_STT → DEEPGRAM_API_KEY`,
  `ELEVEN_API_KEY_TTS → ELEVEN_API_KEY`. Secrets are `SecretStr` and never logged.
- `DATABASE_URL` accepts `postgresql://…` (incl. Neon `?sslmode=require`) and is normalised to `postgresql+asyncpg`
  for the app and `postgresql+psycopg` for Alembic/Celery.
- Alembic baseline migration enables `vector` and `btree_gist` extensions.
- `GET /api/health` → `200 {"status":"ok","database":"ok","redis":"ok","process_id":"<hex>"}`; if a dependency is down
  → `503` with that component `"error"`.
- Each FastAPI process creates a unique `process_id` in its lifespan (used by F07).
- CORS origins from `CORS_ORIGINS` (comma-separated).
- Frontend: routes `/` (call simulator placeholder), `/admin/login`, `/business/login`, `/receptionist/login`
  (placeholders); top navigation with links "Admin", "Business", "Receptionist"; API base URL from `VITE_API_BASE_URL`.

## Test plan
- Unit: secrets parsing (whitespace, comments, aliases, env override), DB URL normalisation (asyncpg/psycopg, sslmode).
- API: health 200 with live DB+Redis; health 503 when Redis URL points to a closed port.
- Frontend unit (Vitest): navigation renders three role links.
- E2E (Playwright): home page loads, nav links navigate to the three login routes.

## Acceptance criteria
- AC-00.1 `docker compose up -d postgres redis` starts both containers healthy on ports 55432/46379.
- AC-00.2 `alembic upgrade head` succeeds on an empty database and the `vector` and `btree_gist` extensions exist.
- AC-00.3 `GET /api/health` returns 200 with `database:"ok"`, `redis:"ok"` and a non-empty `process_id`; two
  processes started on ports 8000 and 8001 report different `process_id`s.
- AC-00.4 With Redis unreachable, `GET /api/health` returns 503 and `redis:"error"`.
- AC-00.5 Settings load every key present in `secrets.txt` (including the two aliased keys) and environment variables
  override file values; secret values do not appear in `repr(settings)`.
- AC-00.6 The frontend dev server serves the home page; the nav links reach `/admin/login`, `/business/login`,
  `/receptionist/login` (Playwright).
- AC-00.7 `pytest`, `vitest run` and `playwright test` all execute and pass.
- AC-00.8 `git status` never shows `secrets.txt` or `.env` files as tracked/untracked-to-add.
