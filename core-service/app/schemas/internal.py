"""Schemas for the internal API used by bot-service."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


class IdentifyIn(BaseModel):
    channel: Literal["whatsapp", "telegram"]
    external_id: str = Field(min_length=1, max_length=64)
    display_name: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)


class ClientProfileIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, min_length=6, max_length=40)


class BookingIn(BaseModel):
    client_id: uuid.UUID
    service_id: uuid.UUID
    starts_at: datetime
    branch_id: uuid.UUID | None = None
    professional_id: uuid.UUID | None = None
    channel: Literal["whatsapp", "telegram"]
    idempotency_key: str | None = Field(default=None, max_length=80)


class ClientRescheduleIn(BaseModel):
    client_id: uuid.UUID
    starts_at: datetime
    professional_id: uuid.UUID | None = None
    dry_run: bool = False  # validate + preview without changing anything


class HandoffMessageIn(BaseModel):
    direction: Literal["in", "out"]
    text: str = Field(min_length=1, max_length=4000)


class ClientCancelIn(BaseModel):
    client_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=300)


class HandoffIn(BaseModel):
    channel: Literal["whatsapp", "telegram"]
    external_user_id: str
    client_id: uuid.UUID | None = None
    summary: str = Field(min_length=1, max_length=4000)
    transcript: list[dict] = Field(default_factory=list, max_length=50)


class KnowledgeSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=5, ge=1, le=10)
    branch_id: uuid.UUID | None = None
