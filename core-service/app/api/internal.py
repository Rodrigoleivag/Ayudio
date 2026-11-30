"""Internal API for bot-service (X-Internal-Api-Key). The bot never talks to the DB directly and the
LLM never chooses tenant or client identifiers: bot-service injects them from the verified channel."""

import uuid
from collections import defaultdict
from datetime import date, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..jobs.queue import enqueue
from ..models import (
    Booking,
    BookingStatus,
    Channel,
    ChannelConfig,
    Client,
    Company,
    Faq,
    Handoff,
    HandoffStatus,
    Professional,
    ProfessionalService,
    Service,
)
from ..schemas.internal import (
    BookingIn,
    ClientCancelIn,
    ClientProfileIn,
    ClientRescheduleIn,
    HandoffIn,
    HandoffMessageIn,
    IdentifyIn,
    KnowledgeSearchIn,
)
from ..security import decrypt_secrets
from ..services import bookings as booking_svc
from ..services.availability import AvailabilityQuery, branch_tz, find_slots
from ..services.timeutil import WEEKDAYS_ES, format_price, format_price_range, utcnow
from .common import list_branches, owned
from .deps import get_internal_company, require_internal_key
from .serializers import booking_out, channel_ready, slot_out

router = APIRouter(prefix="/internal", tags=["internal (bot-service)"], dependencies=[Depends(require_internal_key)])


# ---------------------------------------------------------------- channel routing
@router.get("/channels/resolve")
async def resolve_channel(
    channel: Channel,
    external_id: str | None = None,
    company_slug: str | None = None,
    session: AsyncSession = Depends(get_db),
):
    """Maps an inbound webhook to a company: WhatsApp by phone_number_id, Telegram by company slug."""
    stmt = (
        select(ChannelConfig, Company)
        .join(Company, Company.id == ChannelConfig.company_id)
        .where(ChannelConfig.channel == channel)
    )
    if external_id:
        stmt = stmt.where(ChannelConfig.external_id == external_id)
    elif company_slug:
        stmt = stmt.where(Company.slug == company_slug)
    else:
        raise HTTPException(422, "external_id or company_slug required")
    row = (await session.execute(stmt)).first()
    if not row:
        raise HTTPException(404, "Channel not configured")
    cfg, company = row
    return {
        "company_id": company.id,
        "company_slug": company.slug,
        "company_name": company.name,
        "company_active": company.active,
        "enabled": channel_ready(cfg) and company.active,
        "external_id": cfg.external_id,
        "public_handle": cfg.public_handle,
        "credentials": decrypt_secrets(cfg.credentials_encrypted),
        "voice_replies_enabled": company.voice_replies_enabled,
    }


# ---------------------------------------------------------------- company context for the assistant
def _hours_text(hours) -> str:
    by_day = defaultdict(list)
    for h in hours:
        by_day[h.weekday].append(f"{h.opens_at:%H:%M}-{h.closes_at:%H:%M}")
    return "; ".join(f"{WEEKDAYS_ES[d]} {', '.join(v)}" for d, v in sorted(by_day.items())) or "sin horario publicado"


@router.get("/companies/{company_id}/context")
async def company_context(company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)):
    branches = [b for b in (await list_branches(session, company)).values() if b.active]
    channels = (await session.execute(select(ChannelConfig).where(ChannelConfig.company_id == company.id))).scalars()
    return {
        "company": {
            "id": company.id,
            "slug": company.slug,
            "name": company.name,
            "tagline": company.tagline,
            "description": company.description,
            "timezone": company.timezone,
            "currency": company.currency,
            "contact_phone": company.contact_phone,
            "contact_email": company.contact_email,
            "website": company.website,
            "bot_persona": company.bot_persona,
            "require_client_email": company.require_client_email,
            "voice_replies_enabled": company.voice_replies_enabled,
        },
        "policies": {
            "cancel_min_hours": company.cancel_min_hours,
            "late_cancel_fee_pct": company.late_cancel_fee_pct,
            "min_booking_notice_minutes": company.min_booking_notice_minutes,
            "booking_horizon_days": company.booking_horizon_days,
            "max_active_bookings_per_client": company.max_active_bookings_per_client,
        },
        "branches": [
            {
                "id": b.id,
                "name": b.name,
                "address": b.address,
                "city": b.city,
                "phone": b.phone,
                "maps_url": b.maps_url,
                "directions": b.directions,
                "timezone": str(branch_tz(b, company)),
                "hours": _hours_text(b.hours),
            }
            for b in sorted(branches, key=lambda b: b.name)
        ],
        "channels": {c.channel.value: {"enabled": c.enabled, "public_handle": c.public_handle} for c in channels},
    }


@router.get("/companies/{company_id}/services")
async def services(
    branch_id: uuid.UUID | None = None,
    category: str | None = None,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    svcs = (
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
    links = (
        await session.execute(
            select(ProfessionalService, Professional)
            .join(Professional, Professional.id == ProfessionalService.professional_id)
            .where(Professional.company_id == company.id, Professional.active.is_(True))
        )
    ).all()
    branches = await list_branches(session, company)
    out = []
    for s in svcs:
        if category and category.lower() not in s.category.lower():
            continue
        pros = [
            (link, p)
            for link, p in links
            if link.service_id == s.id
            and branches[p.branch_id].active
            and (branch_id is None or p.branch_id == branch_id)
        ]
        if not pros:
            continue  # not bookable anywhere (or not at the requested branch)
        prices = sorted({link.price_override if link.price_override is not None else s.price for link, _ in pros})
        out.append(
            {
                "id": s.id,
                "name": s.name,
                "category": s.category,
                "description": s.description,
                "duration_minutes": s.duration_minutes,
                "price": s.price,
                "price_label": format_price_range(prices, company.currency),
                "professionals": [
                    {
                        "id": p.id,
                        "name": p.full_name,
                        "branch_id": p.branch_id,
                        "branch_name": branches[p.branch_id].name,
                        "price_label": format_price(
                            link.price_override if link.price_override is not None else s.price, company.currency
                        ),
                    }
                    for link, p in pros
                ],
            }
        )
    return out


@router.get("/companies/{company_id}/availability")
async def availability(
    service_id: uuid.UUID,
    date_from: date,
    date_to: date | None = None,
    branch_id: uuid.UUID | None = None,
    professional_id: uuid.UUID | None = None,
    after: time | None = None,
    before: time | None = None,
    group_by_time: bool = True,
    limit: int = Query(default=12, ge=1, le=100),
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    date_to = date_to or date_from
    if (date_to - date_from).days > 14:
        date_to = date_from + timedelta(days=14)
    slots = await find_slots(
        session,
        company,
        AvailabilityQuery(
            service_id=service_id,
            date_from=date_from,
            date_to=date_to,
            branch_id=branch_id,
            professional_id=professional_id,
        ),
    )
    branches = await list_branches(session, company)
    items, seen = [], set()
    for s in slots:
        local = s.starts_at.astimezone(branch_tz(branches[uuid.UUID(s.branch_id)], company)).time()
        if (after and local < after) or (before and local >= before):
            continue
        key = (s.starts_at, s.branch_id)
        if group_by_time and key in seen:
            continue
        seen.add(key)
        items.append(slot_out(s, branches, company))
        if len(items) >= limit:
            break
    return {"slots": items, "truncated": len(items) >= limit}


# ---------------------------------------------------------------- clients
@router.post("/companies/{company_id}/clients/identify")
async def identify(
    data: IdentifyIn, company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)
):
    if data.channel == "whatsapp":
        cond = Client.whatsapp_id == data.external_id
    else:
        try:
            cond = Client.telegram_user_id == int(data.external_id)
        except ValueError as exc:
            raise HTTPException(422, "telegram external_id must be numeric") from exc
    client = (await session.execute(select(Client).where(Client.company_id == company.id, cond))).scalar_one_or_none()
    created = False
    if client is None:
        client = Client(company_id=company.id, full_name=None)
        if data.channel == "whatsapp":
            client.whatsapp_id = data.external_id
            client.phone = data.phone or f"+{data.external_id.lstrip('+')}"
        else:
            client.telegram_user_id = int(data.external_id)
            client.phone = data.phone
        session.add(client)
        await session.flush()
        created = True
    return {"client": _client_out(client, company), "created": created, "profile_name_hint": data.display_name}


def _client_out(c: Client, company: Company) -> dict:
    missing = [f for f in ("full_name",) if not getattr(c, f)]
    if company.require_client_email and not c.email:
        missing.append("email")
    if not c.phone:
        missing.append("phone")
    return {"id": c.id, "full_name": c.full_name, "email": c.email, "phone": c.phone, "missing_fields": missing}


@router.patch("/companies/{company_id}/clients/{client_id}")
async def update_profile(
    client_id: uuid.UUID,
    data: ClientProfileIn,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    client = await owned(session, Client, client_id, company, "Client")
    for k, v in data.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(client, k, v.strip() if isinstance(v, str) else v)
    return _client_out(client, company)


@router.get("/companies/{company_id}/clients/{client_id}/bookings")
async def client_bookings(
    client_id: uuid.UUID, company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)
):
    await owned(session, Client, client_id, company, "Client")
    rows = (
        await session.execute(
            select(Booking)
            .where(
                Booking.company_id == company.id,
                Booking.client_id == client_id,
                Booking.status == BookingStatus.CONFIRMED,
                Booking.starts_at > utcnow(),
            )
            .order_by(Booking.starts_at)
        )
    ).scalars()
    return [booking_out(b, company) for b in rows]


# ---------------------------------------------------------------- bookings
async def _client(session, company, client_id) -> Client:
    return await owned(session, Client, client_id, company, "Client")


@router.post("/companies/{company_id}/bookings/validate")
async def validate_booking(
    data: BookingIn, company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)
):
    """Dry-run used to build a confirmation summary: checks the slot and computes price, nothing is stored."""
    client = await _client(session, company, data.client_id)
    async with session.begin_nested() as sp:
        booking = await booking_svc.create_booking(
            session,
            company,
            client=client,
            service_id=data.service_id,
            starts_at=data.starts_at,
            branch_id=data.branch_id,
            professional_id=data.professional_id,
            channel=data.channel,
        )
        out = booking_out(booking, company)
        await sp.rollback()  # discards the booking AND the enqueued emails/calendar jobs
    out.pop("id"), out.pop("code")
    return out


@router.post("/companies/{company_id}/bookings", status_code=201)
async def create_booking(
    data: BookingIn, company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)
):
    client = await _client(session, company, data.client_id)
    booking = await booking_svc.create_booking(
        session,
        company,
        client=client,
        service_id=data.service_id,
        starts_at=data.starts_at,
        branch_id=data.branch_id,
        professional_id=data.professional_id,
        channel=data.channel,
        idempotency_key=data.idempotency_key,
    )
    return booking_out(booking, company)


@router.get("/companies/{company_id}/bookings/{code}")
async def get_booking(
    code: str,
    client_id: uuid.UUID,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    b = await booking_svc.load_booking(session, company, code=code)
    if b.client_id != client_id:
        raise HTTPException(404, "Reserva no encontrada")
    return booking_out(b, company)


@router.post("/companies/{company_id}/bookings/{code}/reschedule")
async def reschedule(
    code: str,
    data: ClientRescheduleIn,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    b = await booking_svc.load_booking(session, company, code=code, for_update=True)
    if not data.dry_run:
        b = await booking_svc.reschedule_booking(
            session,
            company,
            b,
            starts_at=data.starts_at,
            professional_id=data.professional_id,
            actor="client",
            client_id=data.client_id,
        )
        return booking_out(b, company)
    async with session.begin_nested() as sp:
        b = await booking_svc.reschedule_booking(
            session,
            company,
            b,
            starts_at=data.starts_at,
            professional_id=data.professional_id,
            actor="client",
            client_id=data.client_id,
        )
        out = booking_out(b, company)
        await sp.rollback()  # preview only: no change, no emails, no calendar jobs
    return out


@router.post("/companies/{company_id}/bookings/{code}/cancel")
async def cancel(
    code: str,
    data: ClientCancelIn,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    b = await booking_svc.load_booking(session, company, code=code, for_update=True)
    b = await booking_svc.cancel_booking(
        session, company, b, actor="client", client_id=data.client_id, reason=data.reason
    )
    return booking_out(b, company)


@router.post("/companies/{company_id}/bookings/{code}/confirm-attendance")
async def confirm_attendance(
    code: str,
    data: ClientCancelIn,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    """The client confirmed from the reminder (WhatsApp quick reply)."""
    b = await booking_svc.load_booking(session, company, code=code, for_update=True)
    if b.client_id != data.client_id:
        raise HTTPException(404, "Reserva no encontrada")
    if b.status != BookingStatus.CONFIRMED or b.starts_at <= utcnow():
        raise HTTPException(409, "La reserva ya no está activa")
    b.client_confirmed_at = b.client_confirmed_at or utcnow()
    return booking_out(b, company)


# ---------------------------------------------------------------- handoffs
@router.post("/companies/{company_id}/handoffs", status_code=201)
async def create_handoff(
    data: HandoffIn, company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)
):
    existing = await _open_handoff(session, company, data.channel, data.external_user_id)
    if existing:
        return {"id": existing.id, "status": "already_open"}
    h = Handoff(
        company_id=company.id,
        channel=data.channel,
        external_user_id=data.external_user_id,
        client_id=data.client_id,
        summary=data.summary,
        transcript=data.transcript,
    )
    session.add(h)
    await session.flush()
    if company.admin_notification_email:
        from html import escape

        await enqueue(
            session,
            "email.send",
            {
                "to": company.admin_notification_email,
                "subject": f"Cliente solicita atención humana · {company.name}",
                "html": f"<p>Canal: {escape(data.channel)} · Usuario: {escape(data.external_user_id)}</p>"
                f"<p>{escape(data.summary)}</p><p>Cierra la derivación en el panel para reactivar el asistente.</p>",
                "text": f"Canal: {data.channel} · Usuario: {data.external_user_id}\n\n{data.summary}",
                "from_name": company.name,
                "reply_to": None,
                "ics": None,
                "meta": {"handoff_id": str(h.id)},
            },
            company_id=company.id,
        )
    return {"id": h.id, "status": "open"}


HANDOFF_TTL = timedelta(hours=24)  # the assistant resumes automatically if nobody closes the handoff


async def _open_handoff(session, company: Company, channel: str, external_user_id: str) -> Handoff | None:
    return (
        await session.execute(
            select(Handoff)
            .where(
                Handoff.company_id == company.id,
                Handoff.channel == channel,
                Handoff.external_user_id == external_user_id,
                Handoff.status == HandoffStatus.OPEN,
                Handoff.updated_at > utcnow() - HANDOFF_TTL,
            )
            .order_by(Handoff.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


@router.get("/companies/{company_id}/handoffs/active")
async def active_handoff(
    channel: str,
    external_user_id: str,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    h = await _open_handoff(session, company, channel, external_user_id)
    return {"active": h is not None, "id": h.id if h else None}


@router.post("/companies/{company_id}/handoffs/{handoff_id}/messages", status_code=204)
async def append_handoff_message(
    handoff_id: uuid.UUID,
    data: HandoffMessageIn,
    company: Company = Depends(get_internal_company),
    session: AsyncSession = Depends(get_db),
):
    h = await owned(session, Handoff, handoff_id, company, "Handoff")
    h.transcript = [
        *h.transcript,
        {"role": "user" if data.direction == "in" else "staff", "text": data.text, "at": utcnow().isoformat()},
    ][-200:]


# ---------------------------------------------------------------- knowledge search
@router.post("/companies/{company_id}/knowledge/search")
async def knowledge_search(
    data: KnowledgeSearchIn, company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)
):
    from ..knowledge.search import search

    results = await search(session, company.id, data.query, top_k=data.top_k, branch_id=data.branch_id)
    return {"results": results}


@router.get("/companies/{company_id}/faqs")
async def faqs(company: Company = Depends(get_internal_company), session: AsyncSession = Depends(get_db)):
    rows = (
        await session.execute(
            select(Faq).where(Faq.company_id == company.id, Faq.active.is_(True)).order_by(Faq.position)
        )
    ).scalars()
    return [{"question": f.question, "answer": f.answer} for f in rows]
