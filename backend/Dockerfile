# One image, four Railway services (Settings → Deploy → Custom Start Command; see docs/deployment.md):
#   api         (empty: uses CMD below)   Pre-deploy: python -m app.scripts.release   Healthcheck: /api/health
#   voice       python -m app.workers.voice_agent start
#   ingestion   celery -A app.workers.celery_app worker -Q ingestion --concurrency 2 --loglevel INFO
#   dispatcher  python -m app.workers.dispatcher
# Custom start commands run in exec form (no $VAR expansion); only the api needs $PORT, which CMD handles via sh -c.
FROM python:3.12-slim

# UV_NO_CACHE: Railway only accepts cache mounts with a service-specific id, so none are used; this also keeps uv's
# download cache out of the image.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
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
RUN uv sync --frozen --no-dev --no-install-project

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
# "::" listens on IPv6 and IPv4, so the API is reachable over Railway's private network in both dual-stack and
# older IPv6-only environments.
# --timeout-keep-alive: longer than any client keeps an idle connection (the voice worker 5 s, proxies about 60 s), so
# the server never closes one in the instant a request is sent on it. tests/integration/test_keepalive.py checks it.
CMD ["sh", "-c", "exec uvicorn app.main:app --host :: --port ${PORT} --workers ${WEB_CONCURRENCY:-2} --timeout-keep-alive 75 --proxy-headers --forwarded-allow-ips='*'"]
