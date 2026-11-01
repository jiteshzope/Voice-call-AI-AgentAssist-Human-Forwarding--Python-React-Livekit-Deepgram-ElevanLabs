from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import RedisDep, ReceptionistUser, SessionDep
from app.errors import NotFound
from app.models.identity import Business, ReceptionistAssignment, User
from app.models.scheduling import BookedBy
from app.services import booking as booking_service
from app.services.booking import CustomerDetails, SlotView, notify_slot_change
from app.validation import validate_languages, validate_phone

router = APIRouter(prefix="/api/receptionist", tags=["receptionist"])


async def assigned_business(business_id: uuid.UUID, user: ReceptionistUser, session: SessionDep) -> Business:
    business = await session.scalar(
        select(Business).where(Business.id == business_id).options(selectinload(Business.phone_numbers))
    )
    if business is None:
        raise NotFound("Business not found")
    if not await is_assigned(session, user, business.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="You are not assigned to this business")
    return business


async def is_assigned(session, user: User, business_id: uuid.UUID) -> bool:
    return (
        await session.scalar(
            select(ReceptionistAssignment.business_id).where(
                ReceptionistAssignment.receptionist_id == user.id,
                ReceptionistAssignment.business_id == business_id,
            )
        )
        is not None
    )


AssignedBusiness = Annotated[Business, Depends(assigned_business)]


class PhoneNumberOut(BaseModel):
    e164: str
    label: str


class BusinessSummary(BaseModel):
    id: str
    name: str
    customer_languages: list[str]
    phone_numbers: list[PhoneNumberOut]


class BusinessDetail(BusinessSummary):
    description: str
    address: str
    opening_hours: str
    services: str
    timezone: str


def _summary(b: Business) -> dict:
    return {
        "id": str(b.id),
        "name": b.name,
        "customer_languages": list(b.customer_languages),
        "phone_numbers": [PhoneNumberOut(e164=p.e164, label=p.label) for p in b.phone_numbers],
    }


@router.get("/businesses", response_model=list[BusinessSummary])
async def my_businesses(user: ReceptionistUser, session: SessionDep) -> list[BusinessSummary]:
    businesses = await session.scalars(
        select(Business)
        .join(ReceptionistAssignment, ReceptionistAssignment.business_id == Business.id)
        .where(ReceptionistAssignment.receptionist_id == user.id)
        .options(selectinload(Business.phone_numbers))
        .order_by(Business.name)
    )
    return [BusinessSummary(**_summary(b)) for b in businesses]


@router.get("/businesses/{business_id}", response_model=BusinessDetail)
async def business_detail(business: AssignedBusiness) -> BusinessDetail:
    return BusinessDetail(
        **_summary(business),
        description=business.description,
        address=business.address,
        opening_hours=business.opening_hours,
        services=business.services,
        timezone=business.timezone,
    )


@router.get("/businesses/{business_id}/slots", response_model=list[SlotView])
async def business_slots(
    business: AssignedBusiness, session: SessionDep, from_: Annotated[date | None, Query(alias="from")] = None
) -> list[SlotView]:
    return await booking_service.list_slots(session, business, from_)


class BookingRequest(BaseModel):
    customer_name: str = Field(min_length=2, max_length=100)
    customer_email: EmailStr
    customer_phone: str
    notes: str = Field(default="", max_length=500)
    preferred_language: str | None = None
    call_id: uuid.UUID | None = None

    @field_validator("customer_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Name must be at least 2 characters")
        return v

    @field_validator("customer_phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return validate_phone(v)

    @field_validator("preferred_language")
    @classmethod
    def _language(cls, v: str | None) -> str | None:
        return validate_languages([v])[0] if v else None


@router.post(
    "/businesses/{business_id}/slots/{slot_id}/booking", response_model=SlotView, status_code=status.HTTP_201_CREATED
)
async def book_slot(
    slot_id: uuid.UUID,
    body: BookingRequest,
    business: AssignedBusiness,
    user: ReceptionistUser,
    session: SessionDep,
    redis: RedisDep,
) -> SlotView:
    slot = await booking_service.book_slot(
        session,
        business,
        slot_id,
        CustomerDetails(
            customer_name=body.customer_name,
            customer_email=str(body.customer_email).lower(),
            customer_phone=body.customer_phone,
            notes=body.notes.strip(),
            preferred_language=body.preferred_language,
        ),
        booked_by_type=BookedBy.receptionist,
        booked_by_user_id=user.id,
        call_id=body.call_id,
    )
    await notify_slot_change(redis, business.id, slot_id)
    return slot


@router.delete("/businesses/{business_id}/slots/{slot_id}/booking", status_code=204)
async def unbook_slot(
    slot_id: uuid.UUID, business: AssignedBusiness, user: ReceptionistUser, session: SessionDep, redis: RedisDep
) -> Response:
    await booking_service.cancel_booking(session, business.id, slot_id, user.id)
    await notify_slot_change(redis, business.id, slot_id)
    return Response(status_code=204)
