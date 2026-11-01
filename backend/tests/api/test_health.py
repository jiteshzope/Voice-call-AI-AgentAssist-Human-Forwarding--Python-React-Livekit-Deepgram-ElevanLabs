from __future__ import annotations

import httpx
import sqlalchemy as sa

from app.config import Settings, get_settings
from app.main import create_app


async def test_health_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["database"] == "ok"
    assert body["redis"] == "ok"
    assert len(body["process_id"]) == 32


async def test_health_503_when_redis_unreachable() -> None:
    settings = Settings(**{**get_settings().model_dump(), "redis_url": "redis://127.0.0.1:1/0"})
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            response = await c.get("/api/health")
    assert response.status_code == 503
    assert response.json()["redis"] == "error"
    assert response.json()["database"] == "ok"


def test_extensions_installed() -> None:
    """AC-00.2: the baseline migration enables pgvector and btree_gist."""
    engine = sa.create_engine(get_settings().sync_database_url)
    with engine.connect() as conn:
        names = set(conn.execute(sa.text("SELECT extname FROM pg_extension")).scalars())
    engine.dispose()
    assert {"vector", "btree_gist"} <= names
