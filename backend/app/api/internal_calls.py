"""Service-to-service endpoints used by the LiveKit voice worker. All require `X-Internal-Token`."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.dialects.postgresql import insert

from app.config import SUPPORTED_LANGUAGES
from app.deps import RedisDep, SessionDep, require_internal_token
from app.models.calls import Call, CallTranscriptEntry, Speaker
from app.models.identity import Business
from app.models.scheduling import BookedBy
from app.realtime.channels import publish_business_event
from app.services import booking as booking_service
from app.services import calls as call_service
from app.services.booking import CustomerDetails
from app.services.handoff import HandoffService
from app.validation import validate_phone

router = APIRouter(prefix="/internal/calls", tags=["internal"], dependencies=[Depends(require_internal_token)])


async def _call_and_business(session, call_id: uuid.UUID) -> tuple[Call, Business]:
    call = await session.get(Call, call_id)
    if call is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Call not found")
    return call, await session.get(Business, call.business_id)


async def _tool_event(session, call_id: uuid.UUID, tool: str, data: dict) -> None:
    """Audit trail of the AI's tool calls (shown in call history and used by the live scenario report)."""
    await call_service.record_event(session, call_id, f"tool.{tool}", data)
    await session.commit()


class WorkerReady(BaseModel):
    voice_session_id: str = Field(min_length=8, max_length=64)


@router.post("/{call_id}/worker-ready")
async def worker_ready(call_id: uuid.UUID, body: WorkerReady, request: Request, session: SessionDep) -> dict:
    await _call_and_business(session, call_id)
    await session.close()
    ok = await HandoffService(request.app.state).worker_ready(str(call_id), body.voice_session_id)
    if not ok:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Call has ended")
    return {"registered": True}


@router.get("/{call_id}/context")
async def context(call_id: uuid.UUID, session: SessionDep) -> dict:
    call, business = await _call_and_business(session, call_id)
    return {
        "call_id": str(call.id),
        "business": {
            "id": str(business.id),
            "name": business.name,
            "description": business.description,
            "services": business.services,
            "opening_hours": business.opening_hours,
            "address": business.address,
            "timezone": business.timezone,
            "customer_languages": list(business.customer_languages),
        },
        "caller_number": call.customer_phone_number,
        "today": booking_service.local_today(business).isoformat(),
        "weekday": booking_service.local_today(business).strftime("%A"),
        "supported_languages": SUPPORTED_LANGUAGES,
    }


class TranscriptEntry(BaseModel):
    seq: int = Field(ge=0)
    speaker: Speaker
    text: str = Field(min_length=1, max_length=8000)
    language: str | None = Field(default=None, max_length=8)


@router.post("/{call_id}/transcript")
async def add_transcript(call_id: uuid.UUID, body: TranscriptEntry, session: SessionDep) -> dict:
    await _call_and_business(session, call_id)
    result = await session.execute(
        insert(CallTranscriptEntry)
        .values(
            id=uuid.uuid4(),
            call_id=call_id,
            seq=body.seq,
            speaker=body.speaker.value,
            text=body.text,
            language=body.language,
        )
        .on_conflict_do_nothing(constraint="uq_call_transcript_entries_call_seq")
    )
    await session.commit()
    return {"stored": result.rowcount == 1}


class CustomerDetailsUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    email: EmailStr | None = None
    phone: str | None = None
    preferred_language: str | None = None
    concern: str | None = Field(default=None, max_length=2000)

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return validate_phone(v) if v else None

    @field_validator("preferred_language")
    @classmethod
    def _language(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()[:2]
        if v not in SUPPORTED_LANGUAGES:
            raise ValueError(f"Unsupported language {v}")
        return v


@router.patch("/{call_id}/customer")
async def update_customer(
    call_id: uuid.UUID, body: CustomerDetailsUpdate, session: SessionDep, redis: RedisDep
) -> dict:
    call, _ = await _call_and_business(session, call_id)
    mapping = {
        "name": "customer_name",
        "email": "customer_email",
        "phone": "customer_phone",
        "preferred_language": "preferred_language",
        "concern": "customer_concern",
    }
    saved = {}
    for field, column in mapping.items():
        value = getattr(body, field)
        if value:
            setattr(call, column, str(value))
            saved[field] = str(value)
    if saved:
        await call_service.record_event(session, call.id, "customer_details", saved)
    await session.commit()
    if body.preferred_language:
        await redis.hset(f"call:{call_id}", "preferred_language", body.preferred_language)
    return {"saved": saved}


@router.get("/{call_id}/slots")
async def slots_on(call_id: uuid.UUID, session: SessionDep, day: Annotated[date, Query(alias="date")]) -> dict:
    call, business = await _call_and_business(session, call_id)
    slots = await booking_service.available_slots_on(session, business, day)
    await _tool_event(session, call.id, "get_available_slots", {"date": day.isoformat(), "found": len(slots)})
    return {"date": day.isoformat(), "slots": [s.model_dump(mode="json") for s in slots]}


@router.get("/{call_id}/slots/next")
async def next_slots(call_id: uuid.UUID, session: SessionDep) -> dict:
    call, business = await _call_and_business(session, call_id)
    day, slots = await booking_service.next_available_slots(session, business)
    await _tool_event(session, call.id, "get_next_available_slots", {"date": day.isoformat() if day else None})
    return {"date": day.isoformat() if day else None, "slots": [s.model_dump(mode="json") for s in slots]}


class AgentBooking(BaseModel):
    slot_id: uuid.UUID
    customer_name: str = Field(min_length=2, max_length=100)
    customer_email: EmailStr
    customer_phone: str
    notes: str = Field(default="", max_length=500)

    @field_validator("customer_phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return validate_phone(v)


@router.post("/{call_id}/bookings", status_code=status.HTTP_201_CREATED)
async def book(call_id: uuid.UUID, body: AgentBooking, session: SessionDep, redis: RedisDep) -> dict:
    call, business = await _call_and_business(session, call_id)
    slot = await booking_service.book_slot(
        session,
        business,
        body.slot_id,
        CustomerDetails(
            customer_name=body.customer_name,
            customer_email=str(body.customer_email).lower(),
            customer_phone=body.customer_phone,
            notes=body.notes,
            preferred_language=call.preferred_language,
        ),
        booked_by_type=BookedBy.ai,
        call_id=call.id,
    )
    await _tool_event(session, call.id, "book_appointment", {"slot_id": slot.id, "date": slot.date.isoformat()})
    await publish_business_event(
        redis, str(business.id), {"type": "slot.updated", "business_id": str(business.id), "slot_id": slot.id}
    )
    return slot.model_dump(mode="json")


class HandoffRequest(BaseModel):
    reason: str = Field(default="Caller asked for a person", max_length=500)
    preferred_language: str | None = None
    customer_concern: str | None = Field(default=None, max_length=2000)

    @field_validator("preferred_language")
    @classmethod
    def _language(cls, v: str | None) -> str | None:
        if not v:
            return None
        v = v.strip().lower()[:2]
        return v if v in SUPPORTED_LANGUAGES else None


@router.post("/{call_id}/request-handoff")
async def request_handoff(call_id: uuid.UUID, body: HandoffRequest, request: Request, session: SessionDep) -> dict:
    await _call_and_business(session, call_id)
    await session.close()
    result = await HandoffService(request.app.state).request_handoff(
        str(call_id),
        reason=body.reason,
        preferred_language=body.preferred_language,
        customer_concern=body.customer_concern,
    )
    return result.as_dict()


class AiStopped(BaseModel):
    voice_session_id: str
    handoff_id: str


@router.post("/{call_id}/ai-stopped")
async def ai_stopped(call_id: uuid.UUID, body: AiStopped, request: Request) -> dict:
    result = await HandoffService(request.app.state).ai_stopped(str(call_id), body.voice_session_id, body.handoff_id)
    if result == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Call is not awaiting AI shutdown for this session")
    return {"state": "human_active"}


class EndCall(BaseModel):
    reason: str = Field(default="customer_disconnected", max_length=50)


@router.post("/{call_id}/end")
async def end(call_id: uuid.UUID, body: EndCall, request: Request) -> dict:
    ended = await call_service.end_call(request.app.state, call_id, body.reason)
    return {"ended": ended}
