"""Clients and bookings."""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, Timestamps, UUIDPk
from .catalog import Professional, Service
from .tenancy import Branch


class Client(UUIDPk, Timestamps, Base):
    """End customer of a company. Identified per channel (WhatsApp wa_id / Telegram user id)."""

    __tablename__ = "clients"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    full_name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(180))
    phone: Mapped[str | None] = mapped_column(String(40))
    whatsapp_id: Mapped[str | None] = mapped_column(String(40))
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)
    notes: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("company_id", "whatsapp_id", name="uq_clients_company_whatsapp"),
        UniqueConstraint("company_id", "telegram_user_id", name="uq_clients_company_telegram"),
        Index("ix_clients_company_email", "company_id", "email"),
    )


class BookingStatus(str, enum.Enum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    NO_SHOW = "no_show"


ACTIVE_STATUSES = (BookingStatus.CONFIRMED,)


class Booking(UUIDPk, Timestamps, Base):
    __tablename__ = "bookings"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id", ondelete="RESTRICT"), nullable=False)
    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professionals.id", ondelete="RESTRICT"), nullable=False
    )

    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # shown to the client
    blocked_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # ends_at + buffer

    status: Mapped[BookingStatus] = mapped_column(
        Enum(
            BookingStatus,
            name="booking_status",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
            length=20,
        ),
        nullable=False,
        default=BookingStatus.CONFIRMED,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False)  # whatsapp | telegram | admin
    # Price snapshot at booking time (keeps revenue reports stable when prices change).
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)

    late_cancellation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cancellation_fee: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    cancelled_by: Mapped[str | None] = mapped_column(String(20))  # client | admin

    notes: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    calendar_event_id: Mapped[str | None] = mapped_column(String(255))
    calendar_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when the client confirms attendance (e.g. from the WhatsApp reminder button).
    client_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    client: Mapped["Client"] = relationship(lazy="selectin")
    service: Mapped[Service] = relationship(lazy="selectin")
    professional: Mapped[Professional] = relationship(lazy="selectin")
    branch: Mapped[Branch] = relationship(lazy="selectin")

    __table_args__ = (
        CheckConstraint("starts_at < ends_at AND ends_at <= blocked_until", name="time_order"),
        UniqueConstraint("company_id", "idempotency_key", name="uq_bookings_company_idempotency"),
        Index("ix_bookings_company_starts", "company_id", "starts_at"),
        Index("ix_bookings_professional_starts", "professional_id", "starts_at"),
        # The database itself guarantees a professional can never be double-booked,
        # even under concurrent requests (needs the btree_gist extension).
        ExcludeConstraint(
            ("professional_id", "="),
            (text("tstzrange(starts_at, blocked_until, '[)')"), "&&"),
            name="ex_bookings_no_overlap",
            using="gist",
            where=text("status = 'confirmed'"),
        ),
    )


class HandoffStatus(str, enum.Enum):
    OPEN = "open"
    CLOSED = "closed"


class Handoff(UUIDPk, Timestamps, Base):
    """A conversation escalated to a human. While open, the bot stays silent for that user."""

    __tablename__ = "handoffs"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    external_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    transcript: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[HandoffStatus] = mapped_column(
        Enum(
            HandoffStatus,
            name="handoff_status",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
            length=10,
        ),
        nullable=False,
        default=HandoffStatus.OPEN,
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_handoffs_lookup", "company_id", "channel", "external_user_id", "status"),)
