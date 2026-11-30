"""Public, unauthenticated site data for the landing page. Everything comes from the database
(single source of truth) — the landing has no hard-coded prices, hours or addresses."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import ChannelConfig, Company, Faq, Professional, ProfessionalService, Service
from ..services.timeutil import format_price_range
from .common import list_branches
from .internal import _hours_text

router = APIRouter(prefix="/public", tags=["public"])


def _wa_link(number: str | None) -> str | None:
    if not number:
        return None
    digits = "".join(ch for ch in number if ch.isdigit())
    return f"https://wa.me/{digits}" if digits else None


@router.get("/sites/{slug}")
async def site(slug: str, response: Response, session: AsyncSession = Depends(get_db)):
    company = (await session.execute(select(Company).where(Company.slug == slug))).scalar_one_or_none()
    if not company or not company.active:
        raise HTTPException(404, "Site not found")
    branches = [b for b in (await list_branches(session, company)).values() if b.active]
    services = (
        (
            await session.execute(
                select(Service)
                .where(Service.company_id == company.id, Service.active.is_(True))
                .order_by(Service.category, Service.name)
            )
        )
        .scalars()
        .all()
    )
    bookable = set(
        (
            await session.execute(
                select(ProfessionalService.service_id)
                .join(Professional, Professional.id == ProfessionalService.professional_id)
                .where(Professional.company_id == company.id, Professional.active.is_(True))
            )
        ).scalars()
    )
    overrides: dict = {}
    for sid, price in (
        await session.execute(
            select(ProfessionalService.service_id, ProfessionalService.price_override)
            .join(Professional, Professional.id == ProfessionalService.professional_id)
            .where(
                Professional.company_id == company.id,
                Professional.active.is_(True),
                ProfessionalService.price_override.is_not(None),
            )
        )
    ).all():
        overrides.setdefault(sid, set()).add(price)
    categories: dict[str, list] = {}
    for s in services:
        prices = sorted({s.price} | overrides.get(s.id, set()))
        categories.setdefault(s.category, []).append(
            {
                "id": s.id,
                "name": s.name,
                "description": s.description,
                "duration_minutes": s.duration_minutes,
                "price": prices[0],
                "price_max": prices[-1],
                "price_label": format_price_range(prices, company.currency, short=True),
                "bookable": s.id in bookable,
            }
        )
    faqs = (
        (
            await session.execute(
                select(Faq).where(Faq.company_id == company.id, Faq.active.is_(True)).order_by(Faq.position)
            )
        )
        .scalars()
        .all()
    )
    channels = {
        c.channel.value: c
        for c in (await session.execute(select(ChannelConfig).where(ChannelConfig.company_id == company.id))).scalars()
    }
    wa, tg = channels.get("whatsapp"), channels.get("telegram")
    response.headers["Cache-Control"] = "public, max-age=60"
    return {
        "company": {
            "slug": company.slug,
            "name": company.name,
            "tagline": company.tagline,
            "description": company.description,
            "contact_email": company.contact_email,
            "contact_phone": company.contact_phone,
            "website": company.website,
            "instagram_url": company.instagram_url,
            "currency": company.currency,
            "branding": company.branding or {},
        },
        "policies": {"cancel_min_hours": company.cancel_min_hours, "late_cancel_fee_pct": company.late_cancel_fee_pct},
        "branches": [
            {
                "id": b.id,
                "name": b.name,
                "address": b.address,
                "city": b.city,
                "phone": b.phone,
                "maps_url": b.maps_url,
                "directions": b.directions,
                "hours_text": _hours_text(b.hours),
                "hours": [
                    {"weekday": h.weekday, "start": h.opens_at.strftime("%H:%M"), "end": h.closes_at.strftime("%H:%M")}
                    for h in b.hours
                ],
            }
            for b in sorted(branches, key=lambda b: b.name)
        ],
        "services": [{"category": k, "items": v} for k, v in categories.items()],
        "faqs": [{"question": f.question, "answer": f.answer} for f in faqs],
        "contact_channels": {
            "whatsapp": {
                "enabled": bool(wa and wa.enabled and wa.public_handle),
                "url": _wa_link(wa.public_handle) if wa else None,
            }
            if wa
            else {"enabled": False, "url": None},
            "telegram": {
                "enabled": bool(tg and tg.enabled and tg.public_handle),
                "url": f"https://t.me/{tg.public_handle.lstrip('@')}" if tg and tg.public_handle else None,
            }
            if tg
            else {"enabled": False, "url": None},
        },
    }
