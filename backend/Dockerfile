# One image, four processes (choose with the start command):
#   API         uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers ${WEB_CONCURRENCY:-2} --proxy-headers --forwarded-allow-ips=*
#   Voice       python -m app.workers.voice_agent start
#   Ingestion   celery -A app.workers.celery_app worker -Q ingestion --concurrency 2 --loglevel INFO
#   Dispatcher  python -m app.workers.dispatcher
#   Release     python -m app.scripts.release        (alembic upgrade head [+ demo seed if SEED_DEMO_DATA=true])
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=300 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /bin/uv

# libgomp1 is needed by onnxruntime (Silero VAD in the voice worker).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first (cached layer), exactly as locked.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app

# Code and venv stay root-owned (read-only for the app); a recursive chown would duplicate the whole venv in a layer.
# Runtime caches (e.g. model downloads) go to the user's home directory.
RUN useradd --create-home --uid 10001 appuser
USER appuser

ENV PATH="/app/.venv/bin:$PATH" \
    APP_ENV=production \
    PORT=8000

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers ${WEB_CONCURRENCY:-2} --proxy-headers --forwarded-allow-ips='*'"]
