"""Write ready-to-paste variable blocks for the five Railway services (api, voice, ingestion, dispatcher, alloy) and
the Vercel project into `.deploy/`.

    uv run python -m app.scripts.deploy_env --vercel-url https://<project>.vercel.app [--api-url https://<api domain>]

Secrets come from secrets.txt / the environment (the Neon pooled URL from POSTGRESS_DB_CONNECTION_STRING).
JWT_SECRET and INTERNAL_API_TOKEN are generated on the first run and reused afterwards, so re-running (e.g. once the
Railway domain is known) never rotates them. `.deploy/` is gitignored; nothing secret is printed.
"""

from __future__ import annotations

import argparse
import secrets
import sys

from app.config import REPO_ROOT, Settings, get_settings, parse_secrets_file

OUT_DIR = REPO_ROOT / ".deploy"
GENERATED = OUT_DIR / "generated-secrets.env"
MISSING = "<set me>"
API_DOMAIN_PLACEHOLDER = "<api-domain>"

# Railway reference variables: resolved by Railway when the services are named Redis, api and alloy.
REDIS_REF = "${{Redis.REDIS_URL}}"
API_PRIVATE_URL = "http://${{api.RAILWAY_PRIVATE_DOMAIN}}:8000"
ALLOY_OTLP_URL = "http://${{alloy.RAILWAY_PRIVATE_DOMAIN}}:4318"  # the private OpenTelemetry collector
PROD_AGENT_NAME = "egroup-receptionist-prod"  # differs from local dev so LiveKit never routes prod calls to a laptop


def build_blocks(
    settings: Settings, *, jwt_secret: str, internal_token: str, vercel_url: str, api_url: str | None
) -> dict[str, dict[str, str]]:
    def secret(name: str) -> str:
        return settings.secret(name) or MISSING

    database = {"DATABASE_URL": secret("neon_database_url"), "DB_POOLER_MODE": "transaction", "REDIS_URL": REDIS_REF}
    s3 = {
        "AWS_ACCESS_KEY_ID": secret("aws_access_key_id"),
        "AWS_SECRET_ACCESS_KEY": secret("aws_secret_access_key"),
        "AWS_REGION": settings.aws_region,
        "S3_BUCKET_NAME": settings.s3_bucket_name or MISSING,
        "S3_KEY_PREFIX": "documents/prod/",  # inside the IAM policy's documents/*, apart from local dev uploads
    }
    livekit = {
        "LIVEKIT_URL": settings.livekit_url or MISSING,
        "LIVEKIT_API_KEY": secret("livekit_api_key"),
        "LIVEKIT_API_SECRET": secret("livekit_api_secret"),
        "AGENT_NAME": PROD_AGENT_NAME,
    }
    openai = {"OPENAI_API_KEY": secret("openai_api_key")}
    # Every Python service exports traces, metrics and logs to the private Alloy service (same variables each).
    telemetry = {"OTEL_EXPORTER_OTLP_ENDPOINT": ALLOY_OTLP_URL, "DEPLOYMENT_ENVIRONMENT": "production"}

    api_domain = (api_url or f"https://{API_DOMAIN_PLACEHOLDER}").rstrip("/").removeprefix("https://")
    voice = {
        **telemetry,
        "REDIS_URL": REDIS_REF,
        "INTERNAL_API_BASE_URL": API_PRIVATE_URL,
        "INTERNAL_API_TOKEN": internal_token,
        **livekit,
        "DEEPGRAM_API_KEY": secret("deepgram_api_key"),
        "ELEVEN_API_KEY": secret("eleven_api_key"),
        **openai,
        "VOICE_LLM_PROVIDER": "openai",
        "VOICE_LLM_MODEL": settings.voice_llm_model,
        "VOICE_LLM_REASONING_EFFORT": settings.voice_llm_reasoning_effort,
        "VOICE_IDLE_PROCESSES": "2",
    }
    if settings.eleven_voice_id:
        voice["ELEVEN_VOICE_ID"] = settings.eleven_voice_id
    return {
        "railway-api": {
            "PORT": "8000",
            "WEB_CONCURRENCY": "2",
            "JWT_SECRET": jwt_secret,
            "INTERNAL_API_TOKEN": internal_token,
            "CORS_ORIGINS": vercel_url.rstrip("/"),
            **database,
            **s3,
            **livekit,
            **openai,
            "EMBEDDING_PROVIDER": "openai",
            "LLM_PROVIDER": "openai",
            **telemetry,
        },
        "railway-voice": voice,
        "railway-ingestion": {**database, **s3, **openai, "EMBEDDING_PROVIDER": "openai", **telemetry},
        # The dispatcher purges S3 objects of deleted documents (document.purge_s3 outbox events), so it needs S3 too.
        "railway-dispatcher": {**database, **s3, **telemetry},
        # The Alloy collector (infra/alloy): Grafana Cloud OTLP gateway + basic-auth credentials; see
        # docs/deployment.md §1.5 for where to get them.
        "railway-alloy": {
            "GRAFANA_CLOUD_OTLP_ENDPOINT": settings.grafana_cloud_otlp_endpoint or MISSING,
            "GRAFANA_CLOUD_INSTANCE_ID": settings.grafana_cloud_instance_id or MISSING,
            "GRAFANA_CLOUD_API_TOKEN": secret("grafana_cloud_api_token"),
            "ALLOY_QUEUE_DIR": "/var/lib/alloy/queue",
            "ALLOY_MEMORY_LIMIT_MIB": "400",
        },
        "vercel": {
            "VITE_API_BASE_URL": f"https://{api_domain}",
            "VITE_WS_BASE_URL": f"wss://{api_domain}",
            "VITE_DEMO_PREFILL": "false",
        },
    }


def _render(values: dict[str, str]) -> str:
    return "".join(f"{key}={value}\n" for key, value in values.items())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vercel-url", required=True, help="production frontend origin, e.g. https://x.vercel.app")
    parser.add_argument("--api-url", help="Railway public URL of the api service, once generated")
    args = parser.parse_args()
    if not args.vercel_url.startswith("https://"):
        print("--vercel-url must start with https://", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(exist_ok=True)
    generated = parse_secrets_file(GENERATED)
    generated.setdefault("JWT_SECRET", secrets.token_hex(32))
    generated.setdefault("INTERNAL_API_TOKEN", secrets.token_hex(24))
    GENERATED.write_text(_render(generated), encoding="utf-8")

    blocks = build_blocks(
        get_settings(),
        jwt_secret=generated["JWT_SECRET"],
        internal_token=generated["INTERNAL_API_TOKEN"],
        vercel_url=args.vercel_url,
        api_url=args.api_url,
    )
    for name, values in blocks.items():
        path = OUT_DIR / f"{name}.env"
        path.write_text(_render(values), encoding="utf-8")
        missing = [k for k, v in values.items() if v == MISSING or API_DOMAIN_PLACEHOLDER in v]
        note = f" (fill in: {', '.join(missing)})" if missing else ""
        print(f"{path.relative_to(REPO_ROOT)}: {len(values)} variables{note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
