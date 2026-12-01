"""Deployment guards (AC-14.4) and Neon/pooler URL handling (AC-14.5)."""

from __future__ import annotations

import pytest

from app import db
from app.config import Settings, to_async_database_url, to_sync_database_url

SAFE = {
    "app_env": "production",
    "jwt_secret": "x" * 48,
    "internal_api_token": "y" * 32,
    "cors_origins": "https://voiceai.vercel.app",
}


def test_production_settings_accepted_when_safe() -> None:
    Settings(**SAFE).assert_production_ready()


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"jwt_secret": "dev-insecure-jwt-secret-change-me"}, "JWT_SECRET"),
        ({"jwt_secret": "short"}, "JWT_SECRET"),
        ({"internal_api_token": "dev-internal-token"}, "INTERNAL_API_TOKEN"),
        ({"cors_origins": "*"}, "CORS_ORIGINS"),
    ],
)
def test_insecure_production_settings_refuse_to_start(override: dict, message: str) -> None:
    settings = Settings(**{**SAFE, **override})
    with pytest.raises(RuntimeError, match=message):
        settings.assert_production_ready()


def test_api_refuses_to_start(monkeypatch) -> None:
    from app.main import create_app

    with pytest.raises(RuntimeError, match="insecure production settings"):
        create_app(Settings(**{**SAFE, "jwt_secret": "dev-insecure-jwt-secret-change-me"}))


def test_deploy_env_blocks_give_each_service_what_it_checks_and_uses() -> None:
    from app.scripts.deploy_env import MISSING, build_blocks

    settings = Settings(
        _env_file=None, neon_database_url="postgresql://u:p@ep-a-pooler.neon.tech/db?sslmode=require",
        openai_api_key="sk-x", livekit_url="wss://x.livekit.cloud", livekit_api_key="k", livekit_api_secret="s",
        deepgram_api_key="d", eleven_api_key="e", aws_access_key_id="a", aws_secret_access_key="b",
        s3_bucket_name="bucket", grafana_cloud_otlp_endpoint="https://otlp-gateway-prod-eu-west-2.grafana.net/otlp",
        grafana_cloud_instance_id="123456", grafana_cloud_api_token="glc_x",
    )
    blocks = build_blocks(settings, jwt_secret="j" * 64, internal_token="t" * 48,
                          vercel_url="https://app.vercel.app/", api_url="https://api-production.up.railway.app")
    api, voice = blocks["railway-api"], blocks["railway-voice"]

    # Each block passes the production check of the process that loads it.
    Settings(_env_file=None, app_env="production", **{k.lower(): v for k, v in api.items()}).assert_production_ready()
    assert voice["INTERNAL_API_TOKEN"] == api["INTERNAL_API_TOKEN"] and "JWT_SECRET" not in voice
    assert voice["AGENT_NAME"] == api["AGENT_NAME"] != "egroup-receptionist"
    assert api["CORS_ORIGINS"] == "https://app.vercel.app" and api["DB_POOLER_MODE"] == "transaction"
    assert voice["INTERNAL_API_BASE_URL"] == "http://${{api.RAILWAY_PRIVATE_DOMAIN}}:8000" and api["PORT"] == "8000"
    # The dispatcher deletes the S3 objects of removed documents, so it carries the S3 credentials (and no API keys).
    assert set(blocks["railway-dispatcher"]) == {
        "DATABASE_URL", "DB_POOLER_MODE", "REDIS_URL", "OTEL_EXPORTER_OTLP_ENDPOINT", "DEPLOYMENT_ENVIRONMENT",
        "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION", "S3_BUCKET_NAME", "S3_KEY_PREFIX",
    }
    # AC-T8: every Python service sends OTLP to the private Alloy service; Alloy alone holds the Grafana Cloud keys.
    for name in ("railway-api", "railway-voice", "railway-ingestion", "railway-dispatcher"):
        assert blocks[name]["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://${{alloy.RAILWAY_PRIVATE_DOMAIN}}:4318"
        assert blocks[name]["DEPLOYMENT_ENVIRONMENT"] == "production"
        assert not any(k.startswith("GRAFANA_CLOUD") for k in blocks[name])
    alloy = blocks["railway-alloy"]
    assert alloy["GRAFANA_CLOUD_OTLP_ENDPOINT"].startswith("https://otlp-gateway-")
    assert alloy["GRAFANA_CLOUD_INSTANCE_ID"] == "123456" and alloy["GRAFANA_CLOUD_API_TOKEN"] == "glc_x"
    assert alloy["ALLOY_QUEUE_DIR"] == "/var/lib/alloy/queue"
    assert blocks["vercel"] == {"VITE_API_BASE_URL": "https://api-production.up.railway.app",
                                "VITE_WS_BASE_URL": "wss://api-production.up.railway.app", "VITE_DEMO_PREFILL": "false"}
    assert not [k for block in blocks.values() for k, v in block.items() if v == MISSING]


def test_voice_worker_checks_only_the_internal_token() -> None:
    from app.workers.voice_agent.agent import build_server

    livekit = {"livekit_url": "wss://x.livekit.cloud", "livekit_api_key": "k", "livekit_api_secret": "s"}
    # No JWT_SECRET / CORS_ORIGINS on the voice service: it never issues tokens or serves browsers.
    voice = {"app_env": "production", "internal_api_token": "y" * 32, "cors_origins": "*", **livekit}
    build_server(Settings(**voice))
    with pytest.raises(RuntimeError, match="INTERNAL_API_TOKEN"):
        build_server(Settings(**{**voice, "internal_api_token": "dev-internal-token"}))


def test_development_defaults_are_allowed() -> None:
    Settings(app_env="development").assert_production_ready()


def test_neon_url_for_both_drivers() -> None:
    neon = "postgresql://u:p@ep-cool-name-123.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert to_async_database_url(neon) == "postgresql+asyncpg://u:p@ep-cool-name-123.eu-central-1.aws.neon.tech/neondb?ssl=require"
    assert to_sync_database_url(neon) == (
        "postgresql+psycopg://u:p@ep-cool-name-123.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    )


def test_transaction_pooler_disables_prepared_statement_caches(monkeypatch) -> None:
    captured = {}

    def fake_create(url, **kwargs):
        captured["url"], captured["kwargs"] = url, kwargs
        return object()

    monkeypatch.setattr(db, "create_async_engine", fake_create)
    db.create_engine_for(Settings(database_url="postgresql://u:p@pooler.neon.tech/db?sslmode=require",
                                  db_pooler_mode="transaction"))
    assert "prepared_statement_cache_size=0" in captured["url"]
    assert "ssl=require" in captured["url"]
    assert captured["kwargs"]["connect_args"]["statement_cache_size"] == 0
    name_a = captured["kwargs"]["connect_args"]["prepared_statement_name_func"]()
    name_b = captured["kwargs"]["connect_args"]["prepared_statement_name_func"]()
    assert name_a != name_b  # unique names so pooled connections never collide

    db.create_engine_for(Settings(database_url="postgresql://u:p@db/x", db_pooler_mode="session"))
    assert captured["kwargs"]["connect_args"] == {}


def test_sync_engines_disable_prepared_statements_behind_transaction_pooler(monkeypatch) -> None:
    captured = []
    monkeypatch.setattr(db.sa, "create_engine", lambda url, **kwargs: captured.append((url, kwargs)))
    db.create_sync_engine_for(
        Settings(database_url="postgresql://u:p@ep-x-pooler.neon.tech/db?sslmode=require", db_pooler_mode="transaction")
    )
    db.create_sync_engine_for(Settings(database_url="postgresql://u:p@db/x", db_pooler_mode="session"))
    (pooled_url, pooled_kwargs), (_, direct_kwargs) = captured
    assert pooled_url == "postgresql+psycopg://u:p@ep-x-pooler.neon.tech/db?sslmode=require"
    assert pooled_kwargs["connect_args"] == {"prepare_threshold": None}
    assert direct_kwargs["connect_args"] == {}


def test_neon_direct_endpoint_is_derived_from_the_pooled_one() -> None:
    from app.scripts.neon_setup import direct_url

    pooled = "postgresql://u:p@ep-jolly-moon-123-pooler.c-8.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    assert direct_url(pooled) == "postgresql://u:p@ep-jolly-moon-123.c-8.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    assert direct_url("postgresql://u:p@db.example.com/x") == "postgresql://u:p@db.example.com/x"


def test_voice_worker_prewarm_pool_is_bounded() -> None:
    """LiveKit's production default (one idle process per visible CPU) can exhaust memory on a large host."""
    from app.workers.voice_agent.agent import build_server

    base = {**SAFE, "livekit_url": "wss://x.livekit.cloud", "livekit_api_key": "k", "livekit_api_secret": "s"}
    assert build_server(Settings(**base))._num_idle_processes == 2
    assert build_server(Settings(**base, voice_idle_processes=5))._num_idle_processes == 5
