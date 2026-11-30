"""Admin: clients, bookings, availability, handoffs, dashboard stats."""

import uuid
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import Booking, BookingStatus, Client, Handoff, HandoffStatus
from ..schemas.admin import (
    AdminBookingCreate,
    CancelIn,
    ClientOut,
    ClientUpdate,
    HandoffOut,
    RescheduleIn,
    StatusIn,
)
from ..services import bookings as booking_svc
from ..services import messaging
from ..services.availability import AvailabilityQuery, find_slots
from ..services.timeutil import utcnow
from .common import list_branches, owned
from .deps import AdminContext, get_admin_context
from .serializers import booking_out, slot_out

router = APIRouter(prefix="/admin", tags=["admin: operations"])


# ---------------------------------------------------------------- clients
@router.get("/clients", response_model=list[ClientOut])
async def search_clients(
    q: str | None = None,
    limit: int = Query(default=50, le=200),
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(Client).where(Client.company_id == ctx.company.id).order_by(Client.created_at.desc()).limit(limit)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Client.full_name.ilike(like),
                Client.email.ilike(like),
                Client.phone.ilike(like),
                Client.whatsapp_id.ilike(like),
            )
        )
    return (await session.execute(stmt)).scalars().all()


@router.patch("/clients/{client_id}", response_model=ClientOut)
async def update_client(
    client_id: uuid.UUID,
    data: ClientUpdate,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    client = await owned(session, Client, client_id, ctx.company, "Client")
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(client, k, v)
    return client


# ---------------------------------------------------------------- availability
@router.get("/availability")
async def availability(
    service_id: uuid.UUID,
    date_from: date,
    date_to: date | None = None,
    branch_id: uuid.UUID | None = None,
    professional_id: uuid.UUID | None = None,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    branch_id = ctx.branch_scope or branch_id
    slots = await find_slots(
        session,
        ctx.company,
        AvailabilityQuery(
            service_id=service_id,
            date_from=date_from,
            date_to=date_to or date_from,
            branch_id=branch_id,
            professional_id=professional_id,
        ),
    )
    branches = await list_branches(session, ctx.company)
    return [slot_out(s, branches, ctx.company) for s in slots]


# ---------------------------------------------------------------- bookings
@router.get("/bookings")
async def list_bookings(
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    status: BookingStatus | None = None,
    branch_id: uuid.UUID | None = None,
    professional_id: uuid.UUID | None = None,
    client_id: uuid.UUID | None = None,
    code: str | None = None,
    day: date | None = Query(default=None, description="Local day in the company time zone (agenda view)"),
    days: int = Query(default=1, ge=1, le=31),
    limit: int = Query(default=100, le=500),
    offset: int = 0,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    if day is not None:
        tz = ZoneInfo(ctx.company.timezone)
        date_from = datetime.combine(day, time.min, tzinfo=tz)
        date_to = datetime.combine(day + timedelta(days=days), time.min, tzinfo=tz)
    stmt = select(Booking).where(Booking.company_id == ctx.company.id)
    scope = ctx.branch_scope or branch_id
    if scope:
        stmt = stmt.where(Booking.branch_id == scope)
    for cond, expr in (
        (date_from, Booking.starts_at >= date_from),
        (date_to, Booking.starts_at < date_to),
        (status, Booking.status == status),
        (professional_id, Booking.professional_id == professional_id),
        (client_id, Booking.client_id == client_id),
        (code, Booking.code == (code or "").upper()),
    ):
        if cond:
            stmt = stmt.where(expr)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = (await session.execute(stmt.order_by(Booking.starts_at).limit(limit).offset(offset))).scalars().all()
    return {"items": [booking_out(b, ctx.company) for b in rows], "total": total}


async def _booking(session, ctx: AdminContext, booking_id: uuid.UUID) -> Booking:
    b = await booking_svc.load_booking(session, ctx.company, booking_id=booking_id, for_update=True)
    ctx.ensure_branch(b.branch_id)
    return b


@router.get("/bookings/{booking_id}")
async def get_booking(
    booking_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    return booking_out(await _booking(session, ctx, booking_id), ctx.company)


@router.post("/bookings", status_code=201)
async def create_booking(
    data: AdminBookingCreate, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    """Bookings taken by phone / at the front desk."""
    branch_id = data.branch_id
    if ctx.branch_scope:
        ctx.ensure_branch(branch_id or ctx.branch_scope)
        branch_id = ctx.branch_scope
    if data.client_id:
        client = await owned(session, Client, data.client_id, ctx.company, "Client")
    else:
        if not data.client_full_name:
            raise HTTPException(422, "client_id o client_full_name es requerido")
        client = Client(
            company_id=ctx.company.id, full_name=data.client_full_name, email=data.client_email, phone=data.client_phone
        )
        session.add(client)
        await session.flush()
    booking = await booking_svc.create_booking(
        session,
        ctx.company,
        client=client,
        service_id=data.service_id,
        starts_at=data.starts_at,
        channel="admin",
        branch_id=branch_id,
        professional_id=data.professional_id,
        notes=data.notes,
        actor="admin",
    )
    return booking_out(booking, ctx.company)


@router.post("/bookings/{booking_id}/reschedule")
async def reschedule(
    booking_id: uuid.UUID,
    data: RescheduleIn,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    b = await _booking(session, ctx, booking_id)
    b = await booking_svc.reschedule_booking(
        session, ctx.company, b, starts_at=data.starts_at, professional_id=data.professional_id, actor="admin"
    )
    return booking_out(b, ctx.company)


@router.post("/bookings/{booking_id}/cancel")
async def cancel(
    booking_id: uuid.UUID,
    data: CancelIn,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    b = await _booking(session, ctx, booking_id)
    b = await booking_svc.cancel_booking(
        session, ctx.company, b, actor="admin", reason=data.reason, waive_fee=data.waive_fee
    )
    return booking_out(b, ctx.company)


@router.post("/bookings/{booking_id}/status")
async def set_status(
    booking_id: uuid.UUID,
    data: StatusIn,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    b = await _booking(session, ctx, booking_id)
    b = await booking_svc.set_status(session, ctx.company, b, BookingStatus(data.status))
    return booking_out(b, ctx.company)


# ---------------------------------------------------------------- handoffs
@router.get("/handoffs", response_model=list[HandoffOut])
async def list_handoffs(
    status: HandoffStatus | None = HandoffStatus.OPEN,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(Handoff).where(Handoff.company_id == ctx.company.id).order_by(Handoff.created_at.desc()).limit(200)
    if status:
        stmt = stmt.where(Handoff.status == status)
    return (await session.execute(stmt)).scalars().all()


@router.post("/handoffs/{handoff_id}/close", response_model=HandoffOut)
async def close_handoff(
    handoff_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    h = await owned(session, Handoff, handoff_id, ctx.company, "Handoff")
    h.status, h.closed_at = HandoffStatus.CLOSED, utcnow()
    return h


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/handoffs/{handoff_id}/reply", response_model=HandoffOut)
async def reply_handoff(
    handoff_id: uuid.UUID,
    data: ReplyIn,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    """A staff member answers the client on the same channel (delivered by bot-service)."""
    h = await owned(session, Handoff, handoff_id, ctx.company, "Handoff")
    try:
        await messaging.bot_post(
            "/internal/send",
            {"company_slug": ctx.company.slug, "channel": h.channel, "chat_id": h.external_user_id, "text": data.text},
        )
    except messaging.MessagingError as exc:
        raise HTTPException(502, f"No se pudo enviar el mensaje ({exc.status})") from exc
    h.transcript = [
        *h.transcript,
        {"role": "staff", "text": data.text, "by": ctx.user.full_name, "at": utcnow().isoformat()},
    ][-200:]
    return h


# ---------------------------------------------------------------- stats
@router.get("/stats")
async def stats(
    days: int = Query(default=30, ge=1, le=365),
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    since = utcnow() - timedelta(days=days)
    base = select(Booking).where(Booking.company_id == ctx.company.id, Booking.starts_at >= since)
    if ctx.branch_scope:
        base = base.where(Booking.branch_id == ctx.branch_scope)
    sub = base.subquery()
    by_status = dict((await session.execute(select(sub.c.status, func.count()).group_by(sub.c.status))).all())
    revenue = await session.scalar(
        select(func.coalesce(func.sum(sub.c.price), 0)).where(sub.c.status.in_(["completed", "confirmed"]))
    )
    fees = await session.scalar(select(func.coalesce(func.sum(sub.c.cancellation_fee), 0)))
    by_channel = dict((await session.execute(select(sub.c.channel, func.count()).group_by(sub.c.channel))).all())
    upcoming = await session.scalar(
        select(func.count())
        .select_from(Booking)
        .where(
            Booking.company_id == ctx.company.id,
            Booking.status == BookingStatus.CONFIRMED,
            Booking.starts_at >= utcnow(),
        )
    )
    open_handoffs = await session.scalar(
        select(func.count())
        .select_from(Handoff)
        .where(Handoff.company_id == ctx.company.id, Handoff.status == HandoffStatus.OPEN)
    )
    return {
        "days": days,
        "by_status": by_status,
        "by_channel": by_channel,
        "revenue": revenue,
        "cancellation_fees": fees,
        "upcoming_confirmed": upcoming,
        "open_handoffs": open_handoffs,
        "currency": ctx.company.currency,
    }
