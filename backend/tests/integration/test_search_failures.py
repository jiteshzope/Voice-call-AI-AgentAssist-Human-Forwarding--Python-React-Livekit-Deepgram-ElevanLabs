"""Knowledge search when a dependency fails: the two parallel retrievers must both be finished before the caller's session
is closed. Otherwise the connection is lost, and an OpenAI outage empties the API's pool (5 + 10 connections)."""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
import sqlalchemy as sa

from app.rag import retrieval
from app.rag.embeddings import MockEmbedder
from tests.factories import create_business
from tests.integration.handoff_support import INTERNAL

pytestmark = pytest.mark.usefixtures("seeded")


class DownEmbedder(MockEmbedder):
    async def aembed_texts(self, texts):
        raise RuntimeError("embedding service is down")


@pytest.fixture
def business_id() -> uuid.UUID:
    return uuid.UUID(create_business(["en"])["business_id"])


@pytest.fixture
def slow_keyword(monkeypatch):
    """The keyword query is still running when the other retriever fails; records whether it was allowed to finish."""
    finished: list[bool] = []
    original = retrieval._keyword

    async def slow(session, *args):
        await session.execute(sa.text("SELECT pg_sleep(0.25)"))
        result = await original(session, *args)
        finished.append(True)
        return result

    monkeypatch.setattr(retrieval, "_keyword", slow)
    return finished


async def test_a_failed_embedding_waits_for_the_keyword_query(app, business_id, slow_keyword) -> None:
    async with app.state.sessionmaker() as session:
        with pytest.raises(RuntimeError, match="embedding service is down"):
            await retrieval._retrieve_concurrently(session, DownEmbedder(), business_id, "m", "warranty")
        assert slow_keyword == [True]
        assert await session.scalar(sa.text("SELECT 1")) == 1  # nobody else is using the session any more


async def test_an_embedding_outage_does_not_drain_the_connection_pool(app, business_id, slow_keyword) -> None:
    """More failing searches than the pool has connections; the original error is reported every time."""
    pool = app.state.engine.pool
    before = pool.checkedout()
    errors = []

    async def failing_search() -> None:
        try:
            async with app.state.sessionmaker() as session:
                await retrieval.search(session, DownEmbedder(), None, business_id, "warranty", caller="voice")
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")

    for _ in range(4):
        await asyncio.gather(*(failing_search() for _ in range(5)))
    await asyncio.sleep(0.5)
    assert set(errors) == {"RuntimeError: embedding service is down"} and len(errors) == 20
    assert pool.checkedout() == before

    # and the API still answers
    configured = getattr(app.state, "embedder", None)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            url = f"/internal/businesses/{business_id}/knowledge/search"
            app.state.embedder = DownEmbedder()
            assert (await client.post(url, json={"query": "warranty"}, headers=INTERNAL)).status_code == 500
            app.state.embedder = MockEmbedder()
            assert (await client.post(url, json={"query": "warranty"}, headers=INTERNAL)).status_code == 200
    finally:
        app.state.embedder = configured  # None makes the API build the configured one again
    assert pool.checkedout() == before


async def test_a_failed_keyword_query_waits_for_the_vector_search(app, business_id, monkeypatch) -> None:
    vector_finished = []

    async def broken_keyword(*_args):
        raise ValueError("keyword search failed")

    async def slow_vector(session, *_args):
        await session.execute(sa.text("SELECT pg_sleep(0.25)"))
        vector_finished.append(True)
        return []

    monkeypatch.setattr(retrieval, "_keyword", broken_keyword)
    monkeypatch.setattr(retrieval, "_semantic", slow_vector)
    before = app.state.engine.pool.checkedout()
    async with app.state.sessionmaker() as session:
        with pytest.raises(ValueError, match="keyword search failed"):
            await retrieval._retrieve_concurrently(session, MockEmbedder(), business_id, "m", "warranty")
    assert vector_finished == [True] and app.state.engine.pool.checkedout() == before


async def test_a_cancelled_search_leaves_nothing_running(app, business_id, slow_keyword) -> None:
    """The caller hung up or the browser went away while the search was running."""

    class SlowEmbedder(MockEmbedder):
        async def aembed_texts(self, texts):
            await asyncio.sleep(5)

    before = app.state.engine.pool.checkedout()

    async def search() -> None:
        async with app.state.sessionmaker() as session:
            await retrieval._retrieve_concurrently(session, SlowEmbedder(), business_id, "m", "warranty")

    task = asyncio.create_task(search())
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.1)
    assert app.state.engine.pool.checkedout() == before
