"""Call lifecycle: start (DB + Redis routing hash + LiveKit token) and end."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import DomainError, NotFound
from app.models.calls import Call, CallEvent, CallState
from app.models.identity import Business, BusinessPhoneNumber
from app.realtime.channels import call_key
from app.services import livekit_service

CALL_HASH_TTL_S = 6 * 3600


def utcnow() -> datetime:
    return datetime.now(UTC)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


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
        raise NotFound("This number is not in service")
    number, business = row

    call_id = uuid.uuid4()
    room_name = livekit_service.room_name_for(str(call_id))
    customer_access_token = secrets.token_urlsafe(32)
    try:
        participant_token = livekit_service.customer_token(
            settings, call_id=str(call_id), room_name=room_name, display_name=customer_number
        )
    except livekit_service.LiveKitNotConfigured as exc:
        raise DomainError(503, str(exc)) from exc

    session.add(
        Call(
            id=call_id,
            business_id=business.id,
            business_phone_number=number.e164,
            customer_phone_number=customer_number,
            room_name=room_name,
            status=CallState.initiated.value,
            started_at=utcnow(),
            customer_token_hash=hash_token(customer_access_token),
        )
    )
    await session.flush()
    await record_event(session, call_id, "started", {"customer": customer_number, "business_number": number.e164})
    await session.commit()

    await redis.hset(
        call_key(str(call_id)),
        mapping={
            "state": CallState.initiated.value,
            "room_name": room_name,
            "business_id": str(business.id),
            "customer_phone_number": customer_number,
        },
    )
    await redis.expire(call_key(str(call_id)), CALL_HASH_TTL_S)

    return {
        "callId": str(call_id),
        "roomName": room_name,
        "serverUrl": settings.livekit_url,
        "participantToken": participant_token,
        "customerAccessToken": customer_access_token,
        "businessName": business.name,
    }


async def end_call(app_state, call_id: uuid.UUID, reason: str) -> bool:
    """Idempotently end a call everywhere. Returns False if it had already ended."""
    redis: Redis = app_state.redis
    async with app_state.sessionmaker() as session:
        call = await session.get(Call, call_id, with_for_update=True)
        if call is None:
            raise NotFound("Call not found")
        if call.status == CallState.ended.value:
            return False
        previous_state = call.status
        call.status = CallState.ended.value
        call.ended_at = utcnow()
        call.end_reason = reason
        await record_event(session, call_id, "ended", {"reason": reason, "previous_state": previous_state})
        await session.commit()
        room_name = call.room_name

    snapshot = await redis.hgetall(call_key(str(call_id)))
    await redis.hset(call_key(str(call_id)), mapping={"state": CallState.ended.value, "end_reason": reason})

    for hook in getattr(app_state, "call_end_hooks", []):
        await hook(app_state, call_id, snapshot, reason)

    room_service = getattr(app_state, "room_service", None)
    if room_service is not None:
        await room_service.delete_room(room_name)
    return True
