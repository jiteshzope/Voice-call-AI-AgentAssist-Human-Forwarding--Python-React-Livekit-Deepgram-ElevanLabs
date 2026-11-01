"""Handoff orchestration against real Redis + Postgres (LiveKit RoomService faked).

Receptionist presence is placed in Redis under a fake process id; the test subscribes to that process's channel
and to the voice session's channel to observe exactly what the orchestrator routes where.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models.calls import Call, CallEvent
from app.realtime.channels import busy_key, call_key, presence_key, user_connections_key
from app.realtime.presence import presence_value
from app.workers.voice_agent.api_client import InternalApi
from app.workers.voice_agent.control import ControlCallbacks, run_call_control
from tests.factories import seeded_business_id, sync_engine
from tests.helpers import RECEPTIONIST_EMAILS, auth, login, login_as

pytestmark = pytest.mark.usefixtures("seeded")

INTERNAL = {"X-Internal-Token": "test-internal-token"}
FAKE_PROCESS = "proc-under-test"
PASSWORD = "Reception@123"


class FakeRooms:
    def __init__(self) -> None:
        self.participants: dict[str, set[str]] = {}
        self.deleted: list[str] = []

    async def participant_identities(self, room_name: str) -> set[str]:
        return self.participants.get(room_name, set())

    async def delete_room(self, room_name: str) -> None:
        self.deleted.append(room_name)


class Capture:
    """Collects pub/sub messages for the fake API process and one voice session."""

    def __init__(self, redis, voice_session_id: str):
        self.redis = redis
        self.channels = [f"api:{FAKE_PROCESS}", f"voice:{voice_session_id}"]
        self.messages: list[tuple[str, dict]] = []
        self._task: asyncio.Task | None = None

    async def __aenter__(self):
        self._pubsub = self.redis.pubsub()
        await self._pubsub.subscribe(*self.channels)
        self._task = asyncio.create_task(self._run())
        return self

    async def _run(self):
        while True:
            msg = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
            if msg:
                self.messages.append((msg["channel"], json.loads(msg["data"])))

    async def __aexit__(self, *exc):
        self._task.cancel()
        await self._pubsub.aclose()

    def api_payloads(self, type_: str) -> list[dict]:
        return [m[1]["payload"] for m in self.messages if m[0].startswith("api:") and m[1]["payload"]["type"] == type_]

    def voice_events(self, type_: str) -> list[dict]:
        return [m[1] for m in self.messages if m[0].startswith("voice:") and m[1]["type"] == type_]

    async def wait_for(self, predicate, timeout: float = 5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = predicate()
            if result:
                return result
            await asyncio.sleep(0.05)
        raise AssertionError(f"timed out; messages={self.messages}")


@pytest.fixture
async def env(app, client: httpx.AsyncClient):
    redis = app.state.redis
    for pattern in ("presence:*", "busy:*", "handoff:*", "wsconn:user:*", "ratelimit:*"):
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


async def online(env, *names: str) -> None:
    """Mark receptionists as connected to the fake process (presence + user connection route)."""
    for name in names:
        rid = env["ids"][name][0]
        await env["redis"].set(presence_key(rid), presence_value(FAKE_PROCESS, f"conn-{name}"), ex=45)
        await env["redis"].hset(user_connections_key(rid), f"conn-{name}", FAKE_PROCESS)


async def new_call(env, voice_session_id: str) -> str:
    client = env["client"]
    r = await client.post("/api/calls/start", json={"customerPhoneNumber": "+494066969103",
                                                    "businessPhoneNumber": "+493023125100"})
    call_id = r.json()["callId"]
    r = await client.post(f"/internal/calls/{call_id}/worker-ready", json={"voice_session_id": voice_session_id},
                          headers=INTERNAL)
    assert r.status_code == 200
    return call_id


async def request(env, call_id: str, language: str | None) -> dict:
    r = await env["client"].post(f"/internal/calls/{call_id}/request-handoff",
                                 json={"reason": "Caller asked for a person", "preferred_language": language,
                                       "customer_concern": "Needs a quote for a new boiler"}, headers=INTERNAL)
    assert r.status_code == 200, r.text
    return r.json()


def name_of(env, receptionist_id: str) -> str:
    return next(n for n, (rid, _) in env["ids"].items() if rid == receptionist_id)


async def test_eligibility_language_assignment_presence_busy(env) -> None:
    await online(env, "anna", "ravi", "lukas", "sofia")
    vs = uuid.uuid4().hex
    async with Capture(env["redis"], vs) as cap:
        hindi = await request(env, await new_call(env, vs), "hi")
        assert hindi["status"] == "offered" and name_of(env, hindi["receptionist_id"]) == "ravi"
        offer = (await cap.wait_for(lambda: cap.api_payloads("handoff.offered")))[0]
        assert offer["business_name"] == "Müller Haustechnik GmbH"
        assert offer["preferred_language"] == "hi"
        assert offer["customer_concern"] == "Needs a quote for a new boiler"

    german = await request(env, await new_call(env, uuid.uuid4().hex), "de")
    assert name_of(env, german["receptionist_id"]) in ("anna", "lukas")

    spanish = await request(env, await new_call(env, uuid.uuid4().hex), "es")  # Sofia speaks it but is unassigned
    assert spanish == {"status": "no_receptionist_available", "reason": "no_language_match"}

    # Both German speakers unavailable (one busy, one offline) → language matches but nobody online
    for key in await env["redis"].keys("busy:*"):
        await env["redis"].delete(key)
    await env["redis"].set(busy_key(env["ids"]["anna"][0]), "other-call:x")
    await env["redis"].delete(presence_key(env["ids"]["lukas"][0]))
    german2 = await request(env, await new_call(env, uuid.uuid4().hex), "de")
    assert german2 == {"status": "no_receptionist_available", "reason": "none_online_for_language"}

    # After the admin assigns Sofia, Spanish callers reach her
    admin = await login(env["client"], "admin")
    path = f"/api/admin/businesses/{seeded_business_id()}/receptionists/{env['ids']['sofia'][0]}"
    await env["client"].put(path, headers=auth(admin))
    try:
        spanish2 = await request(env, await new_call(env, uuid.uuid4().hex), "es")
        assert spanish2["status"] == "offered" and name_of(env, spanish2["receptionist_id"]) == "sofia"
    finally:
        await env["client"].delete(path, headers=auth(admin))


async def test_atomic_claims_under_concurrency(env) -> None:
    await online(env, "ravi")
    call_a, call_b = await new_call(env, uuid.uuid4().hex), await new_call(env, uuid.uuid4().hex)
    results = await asyncio.gather(request(env, call_a, "hi"), request(env, call_b, "hi"))
    statuses = sorted(r["status"] for r in results)
    assert statuses == ["no_receptionist_available", "offered"]  # one receptionist never gets two calls

    for key in await env["redis"].keys("busy:*"):
        await env["redis"].delete(key)
    await online(env, "anna", "lukas")
    call_c = await new_call(env, uuid.uuid4().hex)
    results = await asyncio.gather(*(request(env, call_c, "de") for _ in range(5)))
    assert sum(r["status"] == "offered" for r in results) == 1  # one call is never offered twice
    assert len(await env["redis"].keys("busy:*")) == 1


async def test_decline_then_next_then_failed_notice(env) -> None:
    await online(env, "anna", "lukas")
    vs = uuid.uuid4().hex
    call_id = await new_call(env, vs)
    async with Capture(env["redis"], vs) as cap:
        first = await request(env, call_id, "de")
        first_name = name_of(env, first["receptionist_id"])
        r = await env["client"].post(f"/api/calls/{call_id}/decline", json={"handoff_id": first["handoff_id"]},
                                     headers=auth(env["ids"][first_name][1]))
        assert r.json() == {"declined": True}
        offers = await cap.wait_for(lambda: len(cap.api_payloads("handoff.offered")) == 2 and cap.api_payloads("handoff.offered"))
        second_id = (await env["redis"].hgetall(call_key(call_id)))["receptionist_id"]
        assert name_of(env, second_id) != first_name
        assert not await env["redis"].exists(busy_key(first["receptionist_id"]))  # first one released
        assert cap.api_payloads("handoff.cancelled")[0]["reason"] == "declined"

        second_name = name_of(env, second_id)
        await env["client"].post(f"/api/calls/{call_id}/decline", json={"handoff_id": offers[1]["handoff_id"]},
                                 headers=auth(env["ids"][second_name][1]))
        failed = await cap.wait_for(lambda: cap.voice_events("handoff.failed"))
        assert failed[0]["call_id"] == call_id
    live = await env["redis"].hgetall(call_key(call_id))
    assert live["state"] == "ai_active" and "receptionist_id" not in live
    assert await env["redis"].keys("busy:*") == []


async def test_offer_timeout_moves_to_next_receptionist(env, monkeypatch) -> None:
    monkeypatch.setattr(env["app"].state.settings, "handoff_offer_timeout_s", 1)
    await online(env, "anna", "lukas")
    vs = uuid.uuid4().hex
    call_id = await new_call(env, vs)
    async with Capture(env["redis"], vs) as cap:
        first = await request(env, call_id, "de")
        # nobody answers: the per-process sweeper expires the offer and offers the call to the other German speaker
        await cap.wait_for(lambda: len(cap.api_payloads("handoff.offered")) >= 2, timeout=6)
        assert cap.api_payloads("handoff.cancelled")[0]["reason"] == "timeout"
        live = await env["redis"].hgetall(call_key(call_id))
        assert live["receptionist_id"] != first["receptionist_id"]
        await cap.wait_for(lambda: cap.voice_events("handoff.failed"), timeout=6)  # second one also times out


async def test_full_acknowledged_handoff_and_completion(env) -> None:
    await online(env, "ravi")
    vs = uuid.uuid4().hex
    call_id = await new_call(env, vs)
    rid, token = env["ids"]["ravi"]
    client = env["client"]
    async with Capture(env["redis"], vs) as cap:
        offer = await request(env, call_id, "hi")
        handoff_id = offer["handoff_id"]

        assert (await client.post(f"/api/calls/{call_id}/accept", json={"handoff_id": "wrong"}, headers=auth(token))).status_code == 409
        other = env["ids"]["anna"][1]
        assert (await client.post(f"/api/calls/{call_id}/accept", json={"handoff_id": handoff_id}, headers=auth(other))).status_code == 409
        accepted = await client.post(f"/api/calls/{call_id}/accept", json={"handoff_id": handoff_id}, headers=auth(token))
        assert accepted.status_code == 200
        body = accepted.json()
        assert body["roomName"] == f"call-{call_id}" and body["participantToken"]
        assert body["context"]["customer_concern"] == "Needs a quote for a new boiler"
        retry = await client.post(f"/api/calls/{call_id}/accept", json={"handoff_id": handoff_id}, headers=auth(token))
        assert retry.status_code == 200  # idempotent

        ready_url = f"/api/calls/{call_id}/receptionist-ready"
        not_joined = await client.post(ready_url, json={"handoff_id": handoff_id}, headers=auth(token))
        assert not_joined.status_code == 409 and "not connected" in not_joined.json()["detail"]
        assert cap.voice_events("receptionist.ready") == []

        env["rooms"].participants[f"call-{call_id}"] = {f"customer-{call_id}", f"receptionist-{rid}"}
        ready = await client.post(ready_url, json={"handoff_id": handoff_id}, headers=auth(token))
        assert ready.json() == {"state": "human_connecting"}
        event = (await cap.wait_for(lambda: cap.voice_events("receptionist.ready")))[0]
        assert event == {"type": "receptionist.ready", "call_id": call_id, "handoff_id": handoff_id}
        assert cap.api_payloads("call.human_active") == []  # not before the AI confirms it stopped

        stopped_url = f"/internal/calls/{call_id}/ai-stopped"
        wrong = await client.post(stopped_url, json={"voice_session_id": "other", "handoff_id": handoff_id}, headers=INTERNAL)
        assert wrong.status_code == 409
        ok = await client.post(stopped_url, json={"voice_session_id": vs, "handoff_id": handoff_id}, headers=INTERNAL)
        assert ok.status_code == 200
        again = await client.post(stopped_url, json={"voice_session_id": vs, "handoff_id": handoff_id}, headers=INTERNAL)
        assert again.status_code == 200
        await cap.wait_for(lambda: cap.api_payloads("call.human_active"))

        current = (await client.get("/api/receptionist/current-call", headers=auth(token))).json()
        assert current["call"]["call_id"] == call_id and current["participantToken"]

        done = await client.post(f"/api/calls/{call_id}/complete", headers=auth(token))
        assert done.status_code == 200
        await cap.wait_for(lambda: cap.api_payloads("call.ended"))
        await cap.wait_for(lambda: cap.voice_events("call.ended"))

    assert await env["redis"].hget(call_key(call_id), "state") == "ended"
    assert not await env["redis"].exists(busy_key(rid))
    assert env["rooms"].deleted == [f"call-{call_id}"]
    assert (await client.get("/api/receptionist/current-call", headers=auth(token))).json() == {"call": None}

    engine = sync_engine()
    with Session(engine) as session:
        call = session.get(Call, uuid.UUID(call_id))
        events = session.scalars(sa.select(CallEvent.type).where(CallEvent.call_id == call.id).order_by(CallEvent.created_at)).all()
    engine.dispose()
    assert call.status == "ended" and call.human_connected_at is not None and str(call.assigned_receptionist_id) == rid
    for expected in ("started", "ai_connected", "handoff_requested", "handoff_offered", "handoff_accepted",
                     "receptionist_joined", "human_active", "ended"):
        assert expected in events, events

    # released: Ravi can be offered the next call
    assert (await request(env, await new_call(env, uuid.uuid4().hex), "hi"))["status"] == "offered"


async def test_customer_hangup_during_offer_releases_receptionist(env) -> None:
    await online(env, "ravi")
    client = env["client"]
    r = await client.post("/api/calls/start", json={"customerPhoneNumber": "+494066969103",
                                                    "businessPhoneNumber": "+493023125100"})
    started = r.json()
    vs = uuid.uuid4().hex
    await client.post(f"/internal/calls/{started['callId']}/worker-ready", json={"voice_session_id": vs}, headers=INTERNAL)
    async with Capture(env["redis"], vs) as cap:
        await request(env, started["callId"], "hi")
        current = (await client.get("/api/receptionist/current-call", headers=auth(env["ids"]["ravi"][1]))).json()
        assert current["offer"]["call_id"] == started["callId"]
        await client.post(f"/api/calls/{started['callId']}/hangup", headers={"X-Call-Token": started["customerAccessToken"]})
        await cap.wait_for(lambda: cap.api_payloads("call.ended"))
    assert not await env["redis"].exists(busy_key(env["ids"]["ravi"][0]))
    assert await env["redis"].zcard("handoff:deadlines") == 0


async def test_voice_session_stops_via_reconciliation_when_ready_message_is_lost(env, app) -> None:
    await online(env, "ravi")
    client = env["client"]
    r = await client.post("/api/calls/start", json={"customerPhoneNumber": "+494066969103",
                                                    "businessPhoneNumber": "+493023125100"})
    call_id = r.json()["callId"]
    vs = uuid.uuid4().hex
    api = InternalApi("http://testserver", "test-internal-token", transport=httpx.ASGITransport(app=app))
    handed_over = asyncio.Event()
    timings = {}

    async def hand_over(call):
        timings["handed_over"] = time.monotonic()
        handed_over.set()

    async def noop(*_):
        return None

    registered = asyncio.Event()
    control = asyncio.create_task(run_call_control(
        env["redis"], api, call_id, vs, ControlCallbacks(hand_over=hand_over, handoff_failed=noop, call_ended=noop),
        registered=registered,
    ))
    await asyncio.wait_for(registered.wait(), 5)
    app.state.drop_ready_publish = True  # simulate the receptionist.ready pub/sub message being lost
    try:
        offer = await request(env, call_id, "hi")
        token = env["ids"]["ravi"][1]
        await client.post(f"/api/calls/{call_id}/accept", json={"handoff_id": offer["handoff_id"]}, headers=auth(token))
        env["rooms"].participants[f"call-{call_id}"] = {f"receptionist-{env['ids']['ravi'][0]}"}
        await client.post(f"/api/calls/{call_id}/receptionist-ready", json={"handoff_id": offer["handoff_id"]},
                          headers=auth(token))
        timings["ready"] = time.monotonic()
        assert await asyncio.wait_for(control, timeout=5) == "handed_off"
    finally:
        await api.aclose()
    assert timings["handed_over"] - timings["ready"] < 3.0
    assert await env["redis"].hget(call_key(call_id), "state") == "human_active"
