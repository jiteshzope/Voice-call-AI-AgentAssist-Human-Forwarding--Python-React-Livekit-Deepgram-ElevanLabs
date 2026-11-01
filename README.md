# eGroup Voice Reception — hybrid AI phone receptionist

A caller "phones" a small business; an AI voice agent answers using the business's knowledge and tools and, when
needed, hands the live call to a human receptionist who speaks the caller's language, along with the conversation
so far. Calls are simulated from the browser, but the voice path is real:
browser ⇄ LiveKit ⇄ Python agent (Deepgram → gpt-5-nano → ElevenLabs).

- Architecture, flows and decisions: [docs/plan/00-overview.md](docs/plan/00-overview.md)
- Feature specs with acceptance criteria: [docs/features/](docs/features/)
- Verification reports per feature: [docs/verification/](docs/verification/)

## Prerequisites
- Docker Desktop, Node 22+, [uv](https://docs.astral.sh/uv/) (installs Python 3.12 automatically)
- `secrets.txt` in the repository root (git-ignored) with AWS, LiveKit, Deepgram, ElevenLabs and OpenAI keys.
  Any key can also be supplied as an environment variable, which takes precedence.

## Quick start (development)
```bash
docker compose up -d postgres redis              # Postgres+pgvector :55432, Redis :56379
cd backend
uv sync                                          # Python deps
uv run alembic upgrade head                      # migrations
uv run python -m app.scripts.devstack            # FastAPI on :8000 and :8001 (+ workers in later features)
cd ../frontend
npm install
npm run dev                                      # http://localhost:5173
```

## Tests
```bash
cd backend && uv run pytest                      # unit + API + integration (mocked LLM/embeddings, moto S3)
uv run pytest -m live                            # opt-in: real OpenAI calls (costs fractions of a cent)
cd ../frontend && npm test                       # Vitest
npm run e2e                                      # Playwright (needs the e2e stack: uv run python -m app.scripts.devstack --e2e)
```
