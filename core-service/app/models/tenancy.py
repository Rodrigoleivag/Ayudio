"""Companies (tenants), branches, admin users and channel configuration."""

import enum
import uuid
from datetime import datetime, time

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, Timestamps, UUIDPk


class Company(UUIDPk, Timestamps, Base):
    """A tenant: one beauty salon business (may have several branches)."""

    __tablename__ = "companies"

    slug: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    legal_name: Mapped[str | None] = mapped_column(String(160))
    tagline: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="America/Santiago")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="CLP")
    locale: Mapped[str] = mapped_column(String(10), nullable=False, default="es-CL")
    contact_email: Mapped[str | None] = mapped_column(String(180))
    contact_phone: Mapped[str | None] = mapped_column(String(40))
    website: Mapped[str | None] = mapped_column(String(200))
    instagram_url: Mapped[str | None] = mapped_column(String(200))
    # {"primary_color": "#ec4899", "secondary_color": "#8b5cf6", "logo_url": "...", "gallery": [...]}
    branding: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Optional extra instructions for the assistant's tone (e.g. "trato de usted").
    bot_persona: Mapped[str | None] = mapped_column(Text)

    # --- Booking policies (per company) ---
    cancel_min_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    late_cancel_fee_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    min_booking_notice_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    booking_horizon_days: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    slot_grid_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    max_active_bookings_per_client: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    voice_replies_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    admin_notification_email: Mapped[str | None] = mapped_column(String(180))
    # Ask the client for an email before booking (confirmation email + .ics to client and professional).
    require_client_email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Fernet-encrypted Google credentials used to write into professionals' calendars:
    # {"type": "service_account", "info": {...}, "subject": "owner@salon.cl"} or
    # {"type": "oauth", "refresh_token": "...", "client_id": "...", "client_secret": "..."}
    calendar_credentials_encrypted: Mapped[str | None] = mapped_column(Text)

    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    branches: Mapped[list["Branch"]] = relationship(back_populates="company", lazy="raise")

    __table_args__ = (
        CheckConstraint("late_cancel_fee_pct BETWEEN 0 AND 100", name="fee_pct_range"),
        CheckConstraint("slot_grid_minutes IN (5, 10, 15, 20, 30, 60)", name="grid_values"),
    )


class Branch(UUIDPk, Timestamps, Base):
    __tablename__ = "branches"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(60), nullable=False)
    address: Mapped[str | None] = mapped_column(String(250))
    city: Mapped[str | None] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(180))
    maps_url: Mapped[str | None] = mapped_column(String(300))
    directions: Mapped[str | None] = mapped_column(Text)  # e.g. "Metro Los Leones, estacionamiento..."
    # Overrides the company timezone when the branch is in another zone.
    timezone: Mapped[str | None] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    company: Mapped[Company] = relationship(back_populates="branches", lazy="raise")
    hours: Mapped[list["BranchHours"]] = relationship(
        back_populates="branch",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="(BranchHours.weekday, BranchHours.opens_at)",
    )

    __table_args__ = (UniqueConstraint("company_id", "slug", name="uq_branches_company_slug"),)


class BranchHours(UUIDPk, Base):
    """Regular weekly opening hours. weekday: 0=Monday ... 6=Sunday (ISO order)."""

    __tablename__ = "branch_hours"

    branch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    opens_at: Mapped[time] = mapped_column(Time, nullable=False)
    closes_at: Mapped[time] = mapped_column(Time, nullable=False)

    branch: Mapped[Branch] = relationship(back_populates="hours", lazy="raise")

    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("opens_at < closes_at", name="open_before_close"),
    )


class UserRole(str, enum.Enum):
    PLATFORM_ADMIN = "platform_admin"  # Ayudio staff: manages companies
    COMPANY_ADMIN = "company_admin"  # salon owner / manager: everything inside the company
    BRANCH_MANAGER = "branch_manager"  # limited to one branch (staff, schedules, bookings)


class User(UUIDPk, Timestamps, Base):
    """Admin-panel account."""

    __tablename__ = "users"

    company_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id", ondelete="SET NULL"))
    email: Mapped[str] = mapped_column(String(180), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role", native_enum=False, values_callable=lambda e: [m.value for m in e], length=30),
        nullable=False,
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "(role = 'platform_admin' AND company_id IS NULL) OR (role <> 'platform_admin' AND company_id IS NOT NULL)",
            name="role_company",
        ),
        CheckConstraint("role <> 'branch_manager' OR branch_id IS NOT NULL", name="manager_branch"),
    )


class Channel(str, enum.Enum):
    WHATSAPP = "whatsapp"
    TELEGRAM = "telegram"


class ChannelConfig(UUIDPk, Timestamps, Base):
    """Per-company messaging channel. Credentials are Fernet-encrypted JSON."""

    __tablename__ = "channel_configs"

    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[Channel] = mapped_column(
        Enum(Channel, name="channel", native_enum=False, values_callable=lambda e: [m.value for m in e], length=20),
        nullable=False,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # WhatsApp: Meta phone_number_id (routing key of inbound webhooks). Telegram: bot username.
    external_id: Mapped[str | None] = mapped_column(String(120))
    # WhatsApp: public number in E.164 for wa.me links. Telegram: @username for t.me links.
    public_handle: Mapped[str | None] = mapped_column(String(120))
    credentials_encrypted: Mapped[str | None] = mapped_column(Text)
    # Non-secret options, e.g. WhatsApp reminder template:
    # {"reminder_template": {"enabled": true, "name": "recordatorio_cita", "language": "es",
    #                        "buttons": ["confirm", "reschedule", "cancel"]}}
    settings: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")

    __table_args__ = (
        UniqueConstraint("company_id", "channel", name="uq_channel_configs_company_channel"),
        UniqueConstraint("channel", "external_id", name="uq_channel_configs_channel_external"),
    )
