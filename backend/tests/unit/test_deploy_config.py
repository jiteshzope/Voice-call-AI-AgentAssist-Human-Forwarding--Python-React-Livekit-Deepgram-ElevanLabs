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
