from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Index, String, Text, Uuid, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class AppointmentSlot(Base, TimestampMixin):
    __tablename__ = "appointment_slots"
    __table_args__ = (
        CheckConstraint("end_at > start_at", name="end_after_start"),
        # No two slots of the same business may overlap (touching boundaries are fine: '[)' range).
        ExcludeConstraint(
            ("business_id", "="),
            (text("tstzrange(start_at, end_at, '[)')"), "&&"),
            name="no_overlapping_slots",
            using="gist",
        ),
        Index("ix_appointment_slots_business_start", "business_id", "start_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    bookings: Mapped[list[Booking]] = relationship(back_populates="slot", cascade="all, delete-orphan")


class BookingStatus(str, enum.Enum):
    booked = "booked"
    cancelled = "cancelled"


class BookedBy(str, enum.Enum):
    receptionist = "receptionist"
    ai = "ai"


class Booking(Base, TimestampMixin):
    __tablename__ = "bookings"
    __table_args__ = (
        # Exactly one active booking per slot; cancelled bookings are kept for history.
        Index(
            "uq_bookings_active_slot",
            "slot_id",
            unique=True,
            postgresql_where=text("status = 'booked'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("appointment_slots.id", ondelete="CASCADE"), index=True)
    business_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("businesses.id", ondelete="CASCADE"), index=True)
    customer_name: Mapped[str] = mapped_column(String(100))
    customer_email: Mapped[str] = mapped_column(String(320))
    customer_phone: Mapped[str] = mapped_column(String(20))
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    preferred_language: Mapped[str | None] = mapped_column(String(8))
    status: Mapped[BookingStatus] = mapped_column(
        Enum(BookingStatus, name="booking_status", values_callable=lambda e: [m.value for m in e]),
        default=BookingStatus.booked,
        server_default="booked",
    )
    booked_by_type: Mapped[BookedBy] = mapped_column(
        Enum(BookedBy, name="booked_by_type", values_callable=lambda e: [m.value for m in e])
    )
    booked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    call_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calls.id", ondelete="SET NULL"), index=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    slot: Mapped[AppointmentSlot] = relationship(back_populates="bookings")
