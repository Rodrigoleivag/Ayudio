"""Services offered, professionals (staff), their schedules and FAQs."""

import enum
import uuid
from datetime import datetime, time

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, Timestamps, UUIDPk


class Service(UUIDPk, Timestamps, Base):
    __tablename__ = "services"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    # Preparation/cleaning time blocked after the service; not shown as appointment time.
    buffer_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Amount in the company's currency minor unit (CLP has no decimals -> pesos).
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    professional_links: Mapped[list["ProfessionalService"]] = relationship(back_populates="service", lazy="raise")

    __table_args__ = (
        UniqueConstraint("company_id", "name", name="uq_services_company_name"),
        CheckConstraint("duration_minutes > 0", name="duration_positive"),
        CheckConstraint("buffer_minutes >= 0", name="buffer_non_negative"),
        CheckConstraint("price >= 0", name="price_non_negative"),
    )


class Professional(UUIDPk, Timestamps, Base):
    """Staff member who performs services at one branch."""

    __tablename__ = "professionals"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("branches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str | None] = mapped_column(String(180))
    phone: Mapped[str | None] = mapped_column(String(40))
    role_title: Mapped[str | None] = mapped_column(String(120))  # e.g. "Estilista senior"
    specialties: Mapped[str | None] = mapped_column(Text)  # free text, shown to clients
    bio: Mapped[str | None] = mapped_column(Text)
    google_calendar_id: Mapped[str | None] = mapped_column(String(255))
    calendar_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    calendar_sync_error: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    service_links: Mapped[list["ProfessionalService"]] = relationship(
        back_populates="professional", cascade="all, delete-orphan", lazy="selectin"
    )
    schedule: Mapped[list["StaffSchedule"]] = relationship(
        back_populates="professional",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="(StaffSchedule.weekday, StaffSchedule.starts_at)",
    )


class ProfessionalService(Base):
    """Which services a professional performs, with an optional price override."""

    __tablename__ = "professional_services"

    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professionals.id", ondelete="CASCADE"), primary_key=True
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    price_override: Mapped[int | None] = mapped_column(Integer)

    professional: Mapped[Professional] = relationship(back_populates="service_links", lazy="raise")
    service: Mapped[Service] = relationship(back_populates="professional_links", lazy="selectin")

    __table_args__ = (CheckConstraint("price_override IS NULL OR price_override >= 0", name="override_non_negative"),)


class StaffSchedule(UUIDPk, Base):
    """Regular weekly working hours of a professional. weekday: 0=Monday ... 6=Sunday."""

    __tablename__ = "staff_schedules"

    professional_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("professionals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    starts_at: Mapped[time] = mapped_column(Time, nullable=False)
    ends_at: Mapped[time] = mapped_column(Time, nullable=False)

    professional: Mapped[Professional] = relationship(back_populates="schedule", lazy="raise")

    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("starts_at < ends_at", name="start_before_end"),
    )


class ExceptionKind(str, enum.Enum):
    BLOCK = "block"  # unavailable (holiday, vacation, training, branch closed)
    EXTRA = "extra"  # exceptional attention hours outside the regular schedule


class ScheduleException(UUIDPk, Timestamps, Base):
    """Date-specific exception. professional_id NULL => applies to the whole branch (blocks only)."""

    __tablename__ = "schedule_exceptions"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    professional_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("professionals.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ExceptionKind] = mapped_column(
        Enum(
            ExceptionKind,
            name="exception_kind",
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
            length=10,
        ),
        nullable=False,
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(250))
    # "admin" (created in the panel) or "google" (busy time imported from the professional's calendar).
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="admin", server_default="admin")
    external_ref: Mapped[str | None] = mapped_column(String(255))

    __table_args__ = (
        CheckConstraint("starts_at < ends_at", name="start_before_end"),
        CheckConstraint("kind = 'block' OR professional_id IS NOT NULL", name="extra_needs_professional"),
        CheckConstraint("source IN ('admin', 'google')", name="source_values"),
        Index("ix_schedule_exceptions_prof_source", "professional_id", "source"),
    )


class Faq(UUIDPk, Timestamps, Base):
    __tablename__ = "faqs"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    question: Mapped[str] = mapped_column(String(300), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
