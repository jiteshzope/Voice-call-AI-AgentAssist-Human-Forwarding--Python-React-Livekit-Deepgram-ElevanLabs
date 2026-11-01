from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.deps import AdminUser, SessionDep
from app.models.identity import (
    Business,
    ReceptionistAssignment,
    ReceptionistProfile,
    User,
    UserRole,
)
from app.security import hash_password
from app.validation import validate_languages, validate_password_strength

router = APIRouter(prefix="/api/admin", tags=["admin"])


class BusinessRef(BaseModel):
    id: str
    name: str


class ReceptionistOut(BaseModel):
    id: str
    email: str
    full_name: str
    languages: list[str]
    is_active: bool
    assigned_businesses: list[BusinessRef]


class ReceptionistCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=120)
    password: str
    languages: list[str]

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        return validate_password_strength(v)

    @field_validator("languages")
    @classmethod
    def _languages(cls, v: list[str]) -> list[str]:
        return validate_languages(v)

    @field_validator("full_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 2:
            raise ValueError("Name must be at least 2 characters")
        return v


class ReceptionistBrief(BaseModel):
    id: str
    full_name: str
    languages: list[str]


class PhoneNumberOut(BaseModel):
    id: str
    e164: str
    label: str


class AdminBusinessOut(BaseModel):
    id: str
    name: str
    customer_languages: list[str]
    phone_numbers: list[PhoneNumberOut]
    receptionists: list[ReceptionistBrief]


async def _assignments_by_receptionist(session) -> dict[uuid.UUID, list[BusinessRef]]:
    rows = await session.execute(
        select(ReceptionistAssignment.receptionist_id, Business.id, Business.name)
        .join(Business, Business.id == ReceptionistAssignment.business_id)
        .order_by(Business.name)
    )
    out: dict[uuid.UUID, list[BusinessRef]] = {}
    for receptionist_id, business_id, name in rows:
        out.setdefault(receptionist_id, []).append(BusinessRef(id=str(business_id), name=name))
    return out


def _to_out(user: User, assignments: dict[uuid.UUID, list[BusinessRef]]) -> ReceptionistOut:
    return ReceptionistOut(
        id=str(user.id),
        email=user.email,
        full_name=user.full_name,
        languages=list(user.receptionist_profile.languages) if user.receptionist_profile else [],
        is_active=user.is_active,
        assigned_businesses=assignments.get(user.id, []),
    )


@router.get("/receptionists", response_model=list[ReceptionistOut])
async def list_receptionists(_: AdminUser, session: SessionDep) -> list[ReceptionistOut]:
    users = (
        await session.scalars(
            select(User)
            .where(User.role == UserRole.receptionist)
            .options(selectinload(User.receptionist_profile))
            .order_by(User.full_name)
        )
    ).all()
    assignments = await _assignments_by_receptionist(session)
    return [_to_out(u, assignments) for u in users]


@router.post("/receptionists", response_model=ReceptionistOut, status_code=status.HTTP_201_CREATED)
async def create_receptionist(body: ReceptionistCreate, _: AdminUser, session: SessionDep) -> ReceptionistOut:
    email = body.email.strip().lower()
    if await session.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="A user with this email already exists")
    user = User(
        email=email,
        password_hash=hash_password(body.password),
        full_name=body.full_name,
        role=UserRole.receptionist,
    )
    user.receptionist_profile = ReceptionistProfile(languages=body.languages)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="A user with this email already exists") from None
    await session.refresh(user, attribute_names=["receptionist_profile"])
    return _to_out(user, {})


@router.get("/businesses", response_model=list[AdminBusinessOut])
async def list_businesses(_: AdminUser, session: SessionDep) -> list[AdminBusinessOut]:
    businesses = (
        await session.scalars(select(Business).options(selectinload(Business.phone_numbers)).order_by(Business.name))
    ).all()
    rows = await session.execute(
        select(ReceptionistAssignment.business_id, User.id, User.full_name, ReceptionistProfile.languages)
        .join(User, User.id == ReceptionistAssignment.receptionist_id)
        .join(ReceptionistProfile, ReceptionistProfile.user_id == User.id)
        .order_by(User.full_name)
    )
    by_business: dict[uuid.UUID, list[ReceptionistBrief]] = {}
    for business_id, user_id, full_name, languages in rows:
        by_business.setdefault(business_id, []).append(
            ReceptionistBrief(id=str(user_id), full_name=full_name, languages=list(languages))
        )
    return [
        AdminBusinessOut(
            id=str(b.id),
            name=b.name,
            customer_languages=list(b.customer_languages),
            phone_numbers=[PhoneNumberOut(id=str(p.id), e164=p.e164, label=p.label) for p in b.phone_numbers],
            receptionists=by_business.get(b.id, []),
        )
        for b in businesses
    ]


async def _load_pair(session, business_id: uuid.UUID, receptionist_id: uuid.UUID) -> None:
    if await session.get(Business, business_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Business not found")
    user = await session.get(User, receptionist_id)
    if user is None or user.role != UserRole.receptionist:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Receptionist not found")


@router.put("/businesses/{business_id}/receptionists/{receptionist_id}")
async def assign_receptionist(
    business_id: uuid.UUID, receptionist_id: uuid.UUID, admin: AdminUser, session: SessionDep
) -> dict:
    await _load_pair(session, business_id, receptionist_id)
    await session.execute(
        insert(ReceptionistAssignment)
        .values(receptionist_id=receptionist_id, business_id=business_id, assigned_by=admin.id)
        .on_conflict_do_nothing()
    )
    await session.commit()
    return {"business_id": str(business_id), "receptionist_id": str(receptionist_id), "assigned": True}


@router.delete("/businesses/{business_id}/receptionists/{receptionist_id}", status_code=204)
async def unassign_receptionist(
    business_id: uuid.UUID, receptionist_id: uuid.UUID, _: AdminUser, session: SessionDep
) -> Response:
    await _load_pair(session, business_id, receptionist_id)
    await session.execute(
        delete(ReceptionistAssignment).where(
            ReceptionistAssignment.business_id == business_id,
            ReceptionistAssignment.receptionist_id == receptionist_id,
        )
    )
    await session.commit()
    return Response(status_code=204)
