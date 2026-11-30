"""Shared test configuration.

Environment is set before any `app` import so cached settings point at the test database / Redis db 15 and every
LLM / embedding call is mocked.
"""

from __future__ import annotations

import os

TEST_ENV = {
    "APP_ENV": "test",
    "DATABASE_URL": "postgresql://voiceai:voiceai@127.0.0.1:55432/voiceai_test",
    "REDIS_URL": "redis://127.0.0.1:46379/15",
    "LLM_PROVIDER": "mock",
    "EMBEDDING_PROVIDER": "mock",
    "VOICE_LLM_PROVIDER": "mock",
    "JWT_SECRET": "test-jwt-secret-that-is-long-enough-123456",
    "INTERNAL_API_TOKEN": "test-internal-token",
    # S3 is mocked with moto in tests; these placeholders also guarantee real AWS is never hit by accident.
    "S3_BUCKET_NAME": "voiceai-test-bucket",
    "S3_KEY_PREFIX": "",
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_REGION": "eu-central-1",
}
for key, value in TEST_ENV.items():
    os.environ[key] = value

import subprocess  # noqa: E402
import sys  # noqa: E402
from collections.abc import AsyncIterator, Iterator  # noqa: E402
from pathlib import Path  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
import sqlalchemy as sa  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from app.config import get_settings  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _reset_test_database() -> None:
    settings = get_settings()
    assert settings.database_url.endswith("/voiceai_test"), "refusing to reset a non-test database"
    engine = sa.create_engine(settings.sync_database_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(sa.text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
    engine.dispose()
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        check=True,
        env={**os.environ},
    )


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    _reset_test_database()


class TelemetryCapture:
    """In-memory OpenTelemetry exporters for the whole test session (spans, metrics, logs)."""

    def __init__(self, state, spans, reader, logs) -> None:
        self.state, self.spans, self.reader, self.logs = state, spans, reader, logs

    def flush(self) -> None:
        self.state.force_flush(5.0)

    def finished_spans(self, name: str | None = None, **attributes):
        self.flush()
        return [
            s
            for s in self.spans.get_finished_spans()
            if (name is None or s.name == name) and all(s.attributes.get(k) == v for k, v in attributes.items())
        ]

    def log_records(self):
        self.flush()
        return [item.log_record for item in self.logs.get_finished_logs()]

    def metric_points(self, name: str):
        data = self.reader.get_metrics_data()
        points = []
        for rm in data.resource_metrics if data else ():
            for sm in rm.scope_metrics:
                for metric in sm.metrics:
                    if metric.name == name:
                        points.extend(metric.data.data_points)
        return points

    def counter(self, name: str, **attributes) -> float:
        """Cumulative sum of a counter's data points whose attributes include `attributes`."""
        return sum(
            p.value for p in self.metric_points(name) if all(p.attributes.get(k) == v for k, v in attributes.items())
        )

    def histogram_count(self, name: str, **attributes) -> int:
        return sum(
            p.count for p in self.metric_points(name) if all(p.attributes.get(k) == v for k, v in attributes.items())
        )

    def clear(self) -> None:
        self.flush()
        self.spans.clear()
        self.logs.clear()


@pytest.fixture(scope="session", autouse=True)
def telemetry() -> Iterator[TelemetryCapture]:
    """Real SDK, in-memory exporters: tests assert on spans, metric points and log records without a collector.
    Must be set up before the app fixture creates the app (autouse session fixtures run first)."""
    from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from app.telemetry import configure, instrument

    spans, reader, logs = InMemorySpanExporter(), InMemoryMetricReader(), InMemoryLogRecordExporter()
    state = configure("test", get_settings(), span_exporter=spans, metric_reader=reader, log_exporter=logs)
    instrument.instrument_process()
    instrument.instrument_celery()
    capture = TelemetryCapture(state, spans, reader, logs)
    yield capture
    state.shutdown()


@pytest.fixture(scope="session")
def mock_s3() -> Iterator[None]:
    import boto3
    from moto import mock_aws

    with mock_aws():
        settings = get_settings()
        boto3.client("s3", region_name=settings.aws_region).create_bucket(
            Bucket=settings.s3_bucket_name,
            CreateBucketConfiguration={"LocationConstraint": settings.aws_region},
        )
        yield


@pytest.fixture(scope="session")
def seeded(migrated_database) -> None:
    from sqlalchemy.orm import Session

    from app.scripts.seed import seed

    engine = sa.create_engine(get_settings().sync_database_url)
    with Session(engine) as session, session.begin():
        seed(session)
    engine.dispose()


@pytest.fixture(scope="session")
async def app(mock_s3) -> AsyncIterator[FastAPI]:
    from app.main import create_app

    application = create_app(get_settings())
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


@pytest.fixture
async def env(app: FastAPI, client: httpx.AsyncClient):
    """Call/handoff tests: clean Redis routing state, a fake LiveKit RoomService and logged-in seeded receptionists."""
    from tests.helpers import RECEPTIONIST_EMAILS, auth, login_as
    from tests.integration.handoff_support import PASSWORD, FakeRooms

    redis = app.state.redis
    for pattern in ("presence:*", "busy:*", "handoff:*", "wsconn:user:*", "ratelimit:*", "calls:reaper:*", "webhook:*"):
        for key in await redis.keys(pattern):
            await redis.delete(key)
    rooms = FakeRooms()
    app.state.room_service = rooms
    ids = {}
    for name, email in RECEPTIONIST_EMAILS.items():
        token = await login_as(client, email, PASSWORD, "receptionist")
        ids[name] = ((await client.get("/api/auth/me", headers=auth(token))).json()["id"], token)
    yield {"redis": redis, "rooms": rooms, "ids": ids, "client": client, "app": app}
    app.state.drop_ready_publish = False
