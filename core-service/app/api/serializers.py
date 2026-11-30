"""ORM -> JSON helpers that add local-time fields (clients and admins think in local time)."""

import uuid

from ..models import Booking, Branch, Company, Professional
from ..security import decrypt_secrets
from ..services.availability import branch_tz
from ..services.availability_engine import Slot
from ..services.timeutil import format_local, format_price


def branch_out(b: Branch) -> dict:
    return {
        "id": b.id,
        "name": b.name,
        "slug": b.slug,
        "address": b.address,
        "city": b.city,
        "phone": b.phone,
        "email": b.email,
        "maps_url": b.maps_url,
        "directions": b.directions,
        "timezone": b.timezone,
        "active": b.active,
        "hours": [{"weekday": h.weekday, "start": h.opens_at, "end": h.closes_at} for h in b.hours],
    }


def professional_out(p: Professional) -> dict:
    return {
        "id": p.id,
        "branch_id": p.branch_id,
        "full_name": p.full_name,
        "email": p.email,
        "phone": p.phone,
        "role_title": p.role_title,
        "specialties": p.specialties,
        "bio": p.bio,
        "google_calendar_id": p.google_calendar_id,
        "calendar_synced_at": p.calendar_synced_at,
        "calendar_sync_error": p.calendar_sync_error,
        "active": p.active,
        "services": [
            {"service_id": link.service_id, "price_override": link.price_override} for link in p.service_links
        ],
        "schedule": [{"weekday": s.weekday, "start": s.starts_at, "end": s.ends_at} for s in p.schedule],
    }


def company_out(c: Company) -> dict:
    data = {
        col.name: getattr(c, col.key)
        for col in Company.__table__.columns
        if col.name != "calendar_credentials_encrypted"
    }
    data["has_calendar_credentials"] = bool(c.calendar_credentials_encrypted)
    return data


def booking_out(b: Booking, company: Company) -> dict:
    tz = branch_tz(b.branch, company)
    return {
        "id": b.id,
        "code": b.code,
        "status": b.status.value,
        "channel": b.channel,
        "starts_at": b.starts_at,
        "ends_at": b.ends_at,
        "label": format_local(b.starts_at, tz),
        "local_date": b.starts_at.astimezone(tz).date().isoformat(),
        "local_time": b.starts_at.astimezone(tz).strftime("%H:%M"),
        "service": {"id": b.service_id, "name": b.service.name, "duration_minutes": b.service.duration_minutes},
        "professional": {"id": b.professional_id, "name": b.professional.full_name},
        "branch": {"id": b.branch_id, "name": b.branch.name, "address": b.branch.address},
        "client": {
            "id": b.client_id,
            "full_name": b.client.full_name,
            "email": b.client.email,
            "phone": b.client.phone or b.client.whatsapp_id,
        },
        "price": b.price,
        "currency": b.currency,
        "price_label": format_price(b.price, b.currency),
        "late_cancellation": b.late_cancellation,
        "cancellation_fee": b.cancellation_fee,
        "cancelled_at": b.cancelled_at,
        "cancel_reason": b.cancel_reason,
        "notes": b.notes,
        "calendar_synced": bool(b.calendar_event_id),
        "reminder_sent_at": b.reminder_sent_at,
        "client_confirmed_at": b.client_confirmed_at,
        "created_at": b.created_at,
    }


def slot_out(s: Slot, branches: dict[uuid.UUID, Branch], company: Company) -> dict:
    branch = branches[uuid.UUID(s.branch_id)]
    tz = branch_tz(branch, company)
    loc = s.starts_at.astimezone(tz)
    return {
        "starts_at": s.starts_at,
        "ends_at": s.ends_at,
        "local_date": loc.date().isoformat(),
        "local_time": loc.strftime("%H:%M"),
        "label": format_local(s.starts_at, tz),
        "professional_id": s.professional_id,
        "professional_name": s.professional_name,
        "branch_id": s.branch_id,
        "branch_name": branch.name,
    }


REQUIRED_CREDENTIALS = {"whatsapp": {"access_token"}, "telegram": {"bot_token"}}


def channel_ready(cfg, creds: dict | None = None) -> bool:
    """Enabled AND fully configured (the assistant only operates on ready channels)."""
    creds = creds if creds is not None else decrypt_secrets(cfg.credentials_encrypted)
    return bool(cfg.enabled and cfg.external_id and REQUIRED_CREDENTIALS[cfg.channel.value] <= set(creds))


def channel_out(cfg) -> dict:
    creds = decrypt_secrets(cfg.credentials_encrypted) if cfg.credentials_encrypted else {}
    return {
        "ready": channel_ready(cfg, creds),
        "channel": cfg.channel.value,
        "enabled": cfg.enabled,
        "external_id": cfg.external_id,
        "public_handle": cfg.public_handle,
        "has_credentials": bool(creds),
        "credential_keys": sorted(creds),
        "settings": cfg.settings or {},
    }
