"""Call lifecycle: start (DB + Redis routing hash + LiveKit token), end, and the stale-call reaper."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from opentelemetry import trace
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import DomainError, NotFound
from app.models.calls import Call, CallEvent, CallState
from app.models.identity import Business, BusinessPhoneNumber
from app.realtime.channels import call_key
from app.services import livekit_service
from app.telemetry import metrics as tm
from app.telemetry.context import inject_carrier

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("voiceai.calls")

CALL_HASH_TTL_S = 6 * 3600
ROOM_DELETE_TIMEOUT_S = 10
REAPER_LOCK_KEY = "calls:reaper:lock"
REAPER_BATCH = 200
STATE_LOST_GRACE = timedelta(minutes=10)  # a call whose Redis hash vanished this long after it started is dead

# Atomically mark the live state ended and return what it was. The snapshot and the state change happen in one
# step, so a handoff claimed in the same instant is still visible to the end hooks (and its busy key released).
# KEYS: call  ARGV: end_reason
END_CALL = """
local state = redis.call('HGET', KEYS[1], 'state')
if not state then return nil end
local snapshot = redis.call('HGETALL', KEYS[1])
redis.call('HSET', KEYS[1], 'state', 'ended', 'end_reason', ARGV[1])
return snapshot
"""


def utcnow() -> datetime:
    return datetime.now(UTC)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class CallStartFailed(DomainError):
    def __init__(self, detail: str, reason: str):
        super().__init__(503, detail)
        self.reason = reason


async def record_event(
    session: AsyncSession, call_id: uuid.UUID, type_: str, data: dict[str, Any] | None = None
) -> None:
    session.add(CallEvent(call_id=call_id, type=type_, data=data or {}))


async def start_call(
    session: AsyncSession, redis: Redis, settings: Settings, *, customer_number: str, business_number: str
) -> dict[str, Any]:
    row = (
        await session.execute(
            select(BusinessPhoneNumber, Business)
            .join(Business, Business.id == BusinessPhoneNumber.business_id)
            .where(BusinessPhoneNumber.e164 == business_number)
        )
    ).first()
    if row is None:
        tm.calls_start_failed.add(1, {"reason": "unknown_number"})
        raise NotFound("This number is not in service")
    number, business = row

    call_id = uuid.uuid4()
    with tracer.start_as_current_span(
        "call.start", attributes={"call_id": str(call_id), "business_id": str(business.id)}
    ) as span:
        try:
            result = await _start_call(session, redis, settings, call_id, number, business, customer_number)
        except CallStartFailed as exc:
            tm.calls_start_failed.add(1, {"reason": exc.reason})
            raise
        except Exception:
            tm.calls_start_failed.add(1, {"reason": "error"})
            raise
        span.set_attribute("livekit.room", result["roomName"])
        tm.calls_started.add(1)
        return result


async def _start_call(session, redis, settings, call_id, number, business, customer_number) -> dict[str, Any]:
    room_name = livekit_service.room_name_for(str(call_id))
    customer_access_token = secrets.token_urlsafe(32)
    try:
        # The dispatch metadata carries the trace context: the voice job links its own trace to this one.
        participant_token = livekit_service.customer_token(
            settings, call_id=str(call_id), room_name=room_name, display_name=customer_number, trace=inject_carrier()
        )
    except livekit_service.LiveKitNotConfigured as exc:
        raise CallStartFailed(str(exc), "livekit_not_configured") from exc

    call = Call(
        id=call_id,
        business_id=business.id,
        business_phone_number=number.e164,
        customer_phone_number=customer_number,
        room_name=room_name,
        status=CallState.initiated.value,
        started_at=utcnow(),
        customer_token_hash=hash_token(customer_access_token),
    )
    session.add(call)
    await session.flush()
    await record_event(session, call_id, "started", {"customer": customer_number, "business_number": number.e164})
    await session.commit()

    # The hash and its TTL are written in one MULTI, so the routing record can never exist without an expiry.
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.hset(
                call_key(str(call_id)),
                mapping={
                    "state": CallState.initiated.value,
                    "room_name": room_name,
                    "business_id": str(business.id),
                    "customer_phone_number": customer_number,
                },
            )
            pipe.expire(call_key(str(call_id)), CALL_HASH_TTL_S)
            await pipe.execute()
    except Exception as exc:
        # Without the routing record the voice worker could never register: close the call instead of leaving a
        # caller ringing into nothing.
        logger.exception("Redis unavailable while starting call %s", call_id)
        call.status = CallState.ended.value
        call.ended_at = utcnow()
        call.end_reason = "redis_unavailable"
        await record_event(session, call_id, "ended", {"reason": "redis_unavailable", "error": str(exc)[:500]})
        await session.commit()
        raise CallStartFailed(
            "The call service is temporarily unavailable, please try again", "redis_unavailable"
        ) from exc

    return {
        "callId": str(call_id),
        "roomName": room_name,
        "serverUrl": settings.livekit_url,
        "participantToken": participant_token,
        "customerAccessToken": customer_access_token,
        "businessName": business.name,
    }


def _as_dict(flat: list[str] | None) -> dict[str, str]:
    if not flat:
        return {}
    return dict(zip(flat[::2], flat[1::2], strict=True))


async def end_call(app_state, call_id: uuid.UUID, reason: str) -> bool:
    """Idempotently end a call everywhere. Returns False if it had already ended.

    The Postgres row lock makes concurrent ends idempotent; the Redis END_CALL script snapshots and closes the live
    state atomically; the hooks (release receptionist, notify voice session) run from that snapshot; the LiveKit room
    is deleted last so every participant is disconnected even if a hook failed.
    """
    with tracer.start_as_current_span("call.end", attributes={"call_id": str(call_id), "call.end_reason": reason}):
        return await _end_call(app_state, call_id, reason)


async def _end_call(app_state, call_id: uuid.UUID, reason: str) -> bool:
    redis: Redis = app_state.redis
    span = trace.get_current_span()
    async with app_state.sessionmaker() as session:
        call = await session.get(Call, call_id, with_for_update=True)
        if call is None:
            raise NotFound("Call not found")
        if call.status == CallState.ended.value:
            span.set_attribute("call.already_ended", True)
            return False
        previous_state = call.status
        call.status = CallState.ended.value
        call.ended_at = utcnow()
        call.end_reason = reason
        await record_event(session, call_id, "ended", {"reason": reason, "previous_state": previous_state})
        await session.commit()
        room_name = call.room_name
        duration_s = (call.ended_at - call.started_at).total_seconds()
    span.set_attribute("call.previous_state", previous_state)
    span.set_attribute("call.duration_s", duration_s)
    tm.calls_ended.add(1, {"reason": reason, "previous_state": previous_state})
    tm.call_duration.record(duration_s, {"reason": reason})

    snapshot: dict[str, str] = {}
    try:
        snapshot = _as_dict(await redis.eval(END_CALL, 1, call_key(str(call_id)), reason))
    except Exception:
        logger.exception("Could not close the live state of call %s in Redis", call_id)

    for hook in getattr(app_state, "call_end_hooks", []):
        try:
            await hook(app_state, call_id, snapshot, reason)
        except Exception:
            logger.exception("Call end hook %s failed for call %s", getattr(hook, "__name__", hook), call_id)

    room_service = getattr(app_state, "room_service", None)
    if room_service is not None:
        try:
            await asyncio.wait_for(room_service.delete_room(room_name), ROOM_DELETE_TIMEOUT_S)
        except Exception:
            logger.exception("Could not delete LiveKit room %s", room_name)
    return True


async def reap_stale_calls(app_state) -> list[tuple[str, str]]:
    """End calls that can no longer be live: older than the maximum duration, or whose Redis routing record is
    gone (Redis restart / data loss) while Postgres still says they are running. One process at a time holds the
    lock; every API process attempts it periodically. Returns (call_id, reason) pairs that were ended."""
    redis: Redis = app_state.redis
    settings: Settings = app_state.settings
    if not await redis.set(REAPER_LOCK_KEY, app_state.process_id, nx=True, ex=settings.call_reaper_interval_s - 1):
        return []
    with tracer.start_as_current_span("calls.reap") as span:
        ended = await _reap_stale_calls(app_state)
        span.set_attribute("calls.reaped", len(ended))
        return ended


async def _reap_stale_calls(app_state) -> list[tuple[str, str]]:
    redis: Redis = app_state.redis
    settings: Settings = app_state.settings
    now = utcnow()
    async with app_state.sessionmaker() as session:
        rows = (
            await session.execute(
                select(Call.id, Call.started_at)
                .where(Call.status != CallState.ended.value)
                .order_by(Call.started_at)
                .limit(REAPER_BATCH)
            )
        ).all()
    ended: list[tuple[str, str]] = []
    for call_id, started_at in rows:
        reason = None
        if started_at < now - timedelta(seconds=settings.call_max_duration_s):
            reason = "max_duration"
        elif started_at < now - STATE_LOST_GRACE and not await redis.exists(call_key(str(call_id))):
            reason = "state_lost"
        if reason is None:
            continue
        try:
            if await end_call(app_state, call_id, reason):
                logger.warning("Reaper ended call %s (%s)", call_id, reason)
                tm.calls_reaped.add(1, {"reason": reason})
                ended.append((str(call_id), reason))
        except Exception:
            logger.exception("Reaper could not end call %s", call_id)
    return ended
