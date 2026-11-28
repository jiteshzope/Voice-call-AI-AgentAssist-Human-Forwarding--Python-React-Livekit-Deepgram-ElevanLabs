from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class CallState(str, enum.Enum):
    initiated = "initiated"
    ai_active = "ai_active"
    offered = "offered"
    joining = "joining"
    human_connecting = "human_connecting"
    human_active = "human_active"
    ended = "ended"


class Call(Base, TimestampMixin):
    """Durable record of a (simulated) phone call. Live routing state is mirrored in Redis `call:{id}`."""

    __tablename__ = "calls"
    __table_args__ = (
        Index("ix_calls_business_started", "business_id", "started_at"),
        # Running calls only (the stale-call reaper's scan); stays small however long the history grows.
        Index("ix_calls_active", "started_at", postgresql_where=text("status <> 'ended'")),
        CheckConstraint(
            "status IN ('initiated','ai_active','offered','joining','human_connecting','human_active','ended')",
            name="status_known",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    business_phone_number: Mapped[str] = mapped_column(String(20))
    customer_phone_number: Mapped[str] = mapped_column(String(20))
    room_name: Mapped[str] = mapped_column(String(100), unique=True)
    status: Mapped[str] = mapped_column(String(32), default=CallState.initiated.value)
    preferred_language: Mapped[str | None] = mapped_column(String(8))
    customer_name: Mapped[str | None] = mapped_column(String(100))
    customer_email: Mapped[str | None] = mapped_column(String(320))
    customer_phone: Mapped[str | None] = mapped_column(String(20))
    customer_concern: Mapped[str | None] = mapped_column(Text)
    handoff_reason: Mapped[str | None] = mapped_column(Text)
    assigned_receptionist_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ai_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    handoff_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    human_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    end_reason: Mapped[str | None] = mapped_column(String(50))
    customer_token_hash: Mapped[str] = mapped_column(String(64))


class CallEvent(Base, TimestampMixin):
    __tablename__ = "call_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(50))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Speaker(str, enum.Enum):
    customer = "customer"
    agent = "agent"
    receptionist = "receptionist"
    system = "system"


class CallTranscriptEntry(Base, TimestampMixin):
    __tablename__ = "call_transcript_entries"
    __table_args__ = (UniqueConstraint("call_id", "seq", name="uq_call_transcript_entries_call_seq"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    call_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("calls.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(8))
