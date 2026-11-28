"""WebSocket gateway behaviour in a single process (Starlette TestClient runs the app's own event loop)."""

from __future__ import annotations

import json
import time

import pytest
import redis as sync_redis
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import get_settings
from app.main import create_app
from app.realtime.channels import business_channel, presence_key, user_connections_key
from tests.factories import seeded_business_id
from tests.helpers import RECEPTIONIST_EMAILS, SEED_LOGINS

pytestmark = pytest.mark.usefixtures("seeded", "mock_s3")


@pytest.fixture
def tc():
    with TestClient(create_app(get_settings())) as client:
        yield client


@pytest.fixture
def r():
    client = sync_redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
    yield client
    client.close()


def _token(tc: TestClient, role: str, email: str | None = None, password: str | None = None) -> str:
    e, p = SEED_LOGINS[role]
    resp = tc.post("/api/auth/login", json={"email": email or e, "password": password or p, "role": role})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _ticket(tc: TestClient, token: str) -> str:
    resp = tc.post("/api/realtime/ticket", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    return resp.json()["ticket"]


def _me(tc: TestClient, token: str) -> dict:
    return tc.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()


def test_ticket_requires_auth(tc: TestClient) -> None:
    assert tc.post("/api/realtime/ticket").status_code == 401


def test_invalid_and_reused_tickets_are_rejected(tc: TestClient) -> None:
    for url in ("/ws", "/ws?ticket=bogus"):
        with tc.websocket_connect(url) as ws, pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401

    ticket = _ticket(tc, _token(tc, "business"))
    with tc.websocket_connect(f"/ws?ticket={ticket}") as ws:
        assert ws.receive_json()["type"] == "connection.ready"
    with tc.websocket_connect(f"/ws?ticket={ticket}") as ws, pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_json()
    assert exc.value.code == 4401


def test_receptionist_presence_lifecycle(tc: TestClient, r: sync_redis.Redis) -> None:
    token = _token(tc, "receptionist")
    me = _me(tc, token)
    with tc.websocket_connect(f"/ws?ticket={_ticket(tc, token)}") as ws:
        ready = ws.receive_json()
        assert ready["type"] == "connection.ready"
        presence = json.loads(r.get(presence_key(me["id"])))
        assert presence["connection_id"] == ready["connection_id"]
        assert presence["process_id"] == ready["process_id"]
        assert 0 < r.ttl(presence_key(me["id"])) <= 45
        assert r.hget(user_connections_key(me["id"]), ready["connection_id"]) == ready["process_id"]

        r.expire(presence_key(me["id"]), 10)
        ws.send_json({"type": "heartbeat"})
        assert ws.receive_json() == {"type": "heartbeat.ack"}
        assert r.ttl(presence_key(me["id"])) > 10  # refreshed
    deadline = time.time() + 1
    while r.exists(presence_key(me["id"])) and time.time() < deadline:
        time.sleep(0.05)
    assert not r.exists(presence_key(me["id"]))


def test_business_owner_has_no_presence(tc: TestClient, r: sync_redis.Redis) -> None:
    token = _token(tc, "business")
    me = _me(tc, token)
    with tc.websocket_connect(f"/ws?ticket={_ticket(tc, token)}") as ws:
        ws.receive_json()
        assert not r.exists(presence_key(me["id"]))


def test_older_connection_cannot_touch_newer_presence(tc: TestClient, r: sync_redis.Redis) -> None:
    token = _token(tc, "receptionist", RECEPTIONIST_EMAILS["ravi"], "Reception@123")
    me = _me(tc, token)
    with tc.websocket_connect(f"/ws?ticket={_ticket(tc, token)}") as old:
        old_ready = old.receive_json()
        with tc.websocket_connect(f"/ws?ticket={_ticket(tc, token)}") as new:
            new_ready = new.receive_json()
            assert json.loads(r.get(presence_key(me["id"])))["connection_id"] == new_ready["connection_id"]
            r.expire(presence_key(me["id"]), 7)
            old.send_json({"type": "heartbeat"})
            assert old.receive_json()["type"] == "heartbeat.ack"
            assert r.ttl(presence_key(me["id"])) <= 7  # the old socket did not refresh it
            old.close()
            time.sleep(0.3)
            # the old socket's disconnect did not delete the newer presence
            assert json.loads(r.get(presence_key(me["id"])))["connection_id"] == new_ready["connection_id"]
        assert old_ready["connection_id"] != new_ready["connection_id"]


def test_business_event_reaches_owner_socket(tc: TestClient, r: sync_redis.Redis) -> None:
    token = _token(tc, "business")
    with tc.websocket_connect(f"/ws?ticket={_ticket(tc, token)}") as ws:
        ws.receive_json()
        event = {"type": "document.status", "business_id": seeded_business_id(), "document_id": "d1", "status": "ready"}
        time.sleep(0.2)
        r.publish(business_channel(seeded_business_id()), json.dumps(event))
        assert ws.receive_json() == event


def test_internal_notify_requires_token(tc: TestClient) -> None:
    resp = tc.post("/internal/realtime/notify", json={"user_id": "x", "payload": {}})
    assert resp.status_code == 401


def test_heartbeat_recreates_routing_record_with_ttl(tc: TestClient, r: sync_redis.Redis) -> None:
    """If the routing hash expired between heartbeats, the next heartbeat recreates it with a TTL (never forever)."""
    token = _token(tc, "receptionist")
    me = _me(tc, token)
    with tc.websocket_connect(f"/ws?ticket={_ticket(tc, token)}") as ws:
        ready = ws.receive_json()
        r.delete(user_connections_key(me["id"]))
        ws.send_json({"type": "heartbeat"})
        assert ws.receive_json() == {"type": "heartbeat.ack"}
        assert r.hget(user_connections_key(me["id"]), ready["connection_id"]) == ready["process_id"]
        assert 0 < r.ttl(user_connections_key(me["id"])) <= 60
