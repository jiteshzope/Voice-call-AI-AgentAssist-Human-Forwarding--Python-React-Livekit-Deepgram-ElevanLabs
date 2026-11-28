from __future__ import annotations

import httpx
import pytest

from tests.helpers import RECEPTIONIST_EMAILS, auth, login_as
from tests.integration.handoff_support import PASSWORD, FakeRooms


@pytest.fixture
async def env(app, client: httpx.AsyncClient):
    """Clean Redis routing state, a fake LiveKit RoomService and logged-in seeded receptionists."""
    redis = app.state.redis
    for pattern in ("presence:*", "busy:*", "handoff:*", "wsconn:user:*", "ratelimit:*", "calls:reaper:*"):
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
