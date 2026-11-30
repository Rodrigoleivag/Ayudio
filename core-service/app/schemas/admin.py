"""Admin panel schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from .common import ORM, TimeRange

SLUG = r"^[a-z0-9](?:[a-z0-9-]{0,58}[a-z0-9])?$"
HEX = r"^#[0-9a-fA-F]{6}$"


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    user: "UserOut"


class UserOut(ORM):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    company_id: uuid.UUID | None
    branch_id: uuid.UUID | None
    active: bool


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=10, max_length=128)
    role: Literal["company_admin", "branch_manager"]
    branch_id: uuid.UUID | None = None


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    password: str | None = Field(default=None, min_length=10, max_length=128)
    role: Literal["company_admin", "branch_manager"] | None = None
    branch_id: uuid.UUID | None = None
    active: bool | None = None


class Branding(BaseModel):
    primary_color: str = Field(default="#db2777", pattern=HEX)
    secondary_color: str = Field(default="#7c3aed", pattern=HEX)
    logo_url: str | None = None
    hero_image_url: str | None = None
    gallery: list[str] = Field(default_factory=list, max_length=24)


class CompanyBase(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    legal_name: str | None = None
    tagline: str | None = Field(default=None, max_length=200)
    description: str | None = None
    timezone: str = "America/Santiago"
    currency: str = Field(default="CLP", min_length=3, max_length=3)
    locale: str = "es-CL"
    contact_email: EmailStr | None = None
    contact_phone: str | None = None
    website: str | None = None
    instagram_url: str | None = None
    branding: Branding = Field(default_factory=Branding)
    bot_persona: str | None = Field(default=None, max_length=2000)
    cancel_min_hours: int = Field(default=24, ge=0, le=168)
    late_cancel_fee_pct: int = Field(default=50, ge=0, le=100)
    min_booking_notice_minutes: int = Field(default=60, ge=0, le=10080)
    booking_horizon_days: int = Field(default=60, ge=1, le=365)
    slot_grid_minutes: Literal[5, 10, 15, 20, 30, 60] = 15
    max_active_bookings_per_client: int = Field(default=3, ge=1, le=50)
    voice_replies_enabled: bool = True
    require_client_email: bool = True
    admin_notification_email: EmailStr | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        from zoneinfo import ZoneInfo

        ZoneInfo(v)  # raises if unknown
        return v


class CompanyOut(CompanyBase, ORM):
    id: uuid.UUID
    slug: str
    active: bool
    branding: dict
    has_calendar_credentials: bool = False


class CompanyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    legal_name: str | None = None
    tagline: str | None = None
    description: str | None = None
    timezone: str | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    contact_email: EmailStr | None = None
    contact_phone: str | None = None
    website: str | None = None
    instagram_url: str | None = None
    branding: Branding | None = None
    bot_persona: str | None = Field(default=None, max_length=2000)
    cancel_min_hours: int | None = Field(default=None, ge=0, le=168)
    late_cancel_fee_pct: int | None = Field(default=None, ge=0, le=100)
    min_booking_notice_minutes: int | None = Field(default=None, ge=0, le=10080)
    booking_horizon_days: int | None = Field(default=None, ge=1, le=365)
    slot_grid_minutes: Literal[5, 10, 15, 20, 30, 60] | None = None
    max_active_bookings_per_client: int | None = Field(default=None, ge=1, le=50)
    voice_replies_enabled: bool | None = None
    require_client_email: bool | None = None
    admin_notification_email: EmailStr | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v):
        if v is not None:
            from zoneinfo import ZoneInfo

            ZoneInfo(v)
        return v


class PlatformCompanyCreate(CompanyBase):
    slug: str = Field(pattern=SLUG)
    first_branch: "BranchCreate"
    admin_email: EmailStr
    admin_full_name: str = Field(min_length=1, max_length=120)
    admin_password: str = Field(min_length=10, max_length=128)


class PlatformCompanyUpdate(CompanyUpdate):
    active: bool | None = None


class CalendarCredentialsIn(BaseModel):
    type: Literal["service_account", "oauth"]
    info: dict | None = None
    subject: str | None = None
    refresh_token: str | None = None
    client_id: str | None = None
    client_secret: str | None = None


class BranchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(pattern=SLUG)
    address: str | None = None
    city: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    maps_url: str | None = None
    directions: str | None = None
    timezone: str | None = None
    hours: list[TimeRange] = Field(default_factory=list)


class BranchUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = None
    city: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    maps_url: str | None = None
    directions: str | None = None
    timezone: str | None = None
    active: bool | None = None


class BranchOut(ORM):
    id: uuid.UUID
    name: str
    slug: str
    address: str | None
    city: str | None
    phone: str | None
    email: str | None
    maps_url: str | None
    directions: str | None
    timezone: str | None
    active: bool
    hours: list[TimeRange] = Field(default_factory=list)


class ServiceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=60)
    description: str | None = None
    duration_minutes: int = Field(gt=0, le=720)
    buffer_minutes: int = Field(default=0, ge=0, le=240)
    price: int = Field(ge=0)
    active: bool = True


class ServiceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    category: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = None
    duration_minutes: int | None = Field(default=None, gt=0, le=720)
    buffer_minutes: int | None = Field(default=None, ge=0, le=240)
    price: int | None = Field(default=None, ge=0)
    active: bool | None = None


class ServiceOut(ORM):
    id: uuid.UUID
    name: str
    category: str
    description: str | None
    duration_minutes: int
    buffer_minutes: int
    price: int
    active: bool


class ProfessionalServiceIn(BaseModel):
    service_id: uuid.UUID
    price_override: int | None = Field(default=None, ge=0)


class ProfessionalCreate(BaseModel):
    branch_id: uuid.UUID
    full_name: str = Field(min_length=1, max_length=120)
    email: EmailStr | None = None
    phone: str | None = None
    role_title: str | None = None
    specialties: str | None = None
    bio: str | None = None
    google_calendar_id: str | None = None
    active: bool = True
    services: list[ProfessionalServiceIn] = Field(default_factory=list)
    schedule: list[TimeRange] = Field(default_factory=list)


class ProfessionalUpdate(BaseModel):
    branch_id: uuid.UUID | None = None
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    email: EmailStr | None = None
    phone: str | None = None
    role_title: str | None = None
    specialties: str | None = None
    bio: str | None = None
    google_calendar_id: str | None = None
    active: bool | None = None


class ProfessionalOut(ORM):
    id: uuid.UUID
    branch_id: uuid.UUID
    full_name: str
    email: str | None
    phone: str | None
    role_title: str | None
    specialties: str | None
    bio: str | None
    google_calendar_id: str | None
    active: bool
    services: list[ProfessionalServiceIn] = Field(default_factory=list)
    schedule: list[TimeRange] = Field(default_factory=list)


class ExceptionCreate(BaseModel):
    branch_id: uuid.UUID
    professional_id: uuid.UUID | None = None
    kind: Literal["block", "extra"]
    starts_at: datetime
    ends_at: datetime
    reason: str | None = Field(default=None, max_length=250)


class ExceptionOut(ORM):
    id: uuid.UUID
    source: str = "admin"
    branch_id: uuid.UUID
    professional_id: uuid.UUID | None
    kind: str
    starts_at: datetime
    ends_at: datetime
    reason: str | None


class FaqIn(BaseModel):
    question: str = Field(min_length=3, max_length=300)
    answer: str = Field(min_length=1)
    position: int = 0
    active: bool = True


class FaqUpdate(BaseModel):
    question: str | None = Field(default=None, min_length=3, max_length=300)
    answer: str | None = None
    position: int | None = None
    active: bool | None = None


class FaqOut(FaqIn, ORM):
    id: uuid.UUID


class ClientOut(ORM):
    id: uuid.UUID
    full_name: str | None
    email: str | None
    phone: str | None
    whatsapp_id: str | None
    telegram_user_id: int | None
    notes: str | None
    created_at: datetime


class ClientUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=120)
    email: EmailStr | None = None
    phone: str | None = None
    notes: str | None = None


class AdminBookingCreate(BaseModel):
    client_id: uuid.UUID | None = None
    client_full_name: str | None = None
    client_email: EmailStr | None = None
    client_phone: str | None = None
    service_id: uuid.UUID
    branch_id: uuid.UUID | None = None
    professional_id: uuid.UUID | None = None
    starts_at: datetime
    notes: str | None = None


class RescheduleIn(BaseModel):
    starts_at: datetime
    professional_id: uuid.UUID | None = None


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)
    waive_fee: bool = False


class StatusIn(BaseModel):
    status: Literal["completed", "no_show"]


ReminderParam = Literal["client_name", "service", "datetime", "branch", "professional", "code"]


class ReminderTemplate(BaseModel):
    """A Meta-approved WhatsApp template used for booking reminders (business-initiated messages
    outside the 24 h customer-service window must use approved templates)."""

    enabled: bool = False
    name: str = Field(default="recordatorio_cita", pattern=r"^[a-z0-9_]{1,512}$")
    language: str = Field(default="es", pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    # Values for the template body variables {{1}}, {{2}}, ... in this order.
    params: list[ReminderParam] = Field(
        default_factory=lambda: ["client_name", "service", "datetime", "branch", "code"], max_length=10
    )
    # Quick-reply buttons of the template, in the order they were defined in Meta.
    buttons: list[Literal["confirm", "reschedule", "cancel"]] = Field(
        default_factory=lambda: ["confirm", "reschedule", "cancel"], max_length=3
    )
    hours_before: int = Field(default=24, ge=2, le=72)


class ChannelSettings(BaseModel):
    reminder_template: ReminderTemplate | None = None


class TestReminderIn(BaseModel):
    to: str = Field(min_length=8, max_length=20, description="WhatsApp number in international format, digits only")


class ChannelUpdate(BaseModel):
    enabled: bool | None = None
    external_id: str | None = Field(default=None, max_length=120)
    public_handle: str | None = Field(default=None, max_length=120)
    # Write-only. WhatsApp: {"access_token": "...", "app_secret": "..."}; Telegram: {"bot_token": "..."}
    credentials: dict[str, str] | None = None
    settings: ChannelSettings | None = None


class ChannelOut(BaseModel):
    channel: str
    enabled: bool
    external_id: str | None
    public_handle: str | None
    has_credentials: bool
    credential_keys: list[str]
    settings: dict


class HandoffOut(ORM):
    id: uuid.UUID
    client_id: uuid.UUID | None
    channel: str
    external_user_id: str
    summary: str
    transcript: list
    status: str
    created_at: datetime
    closed_at: datetime | None


TokenOut.model_rebuild()
PlatformCompanyCreate.model_rebuild()
