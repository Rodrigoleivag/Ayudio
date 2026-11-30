"""Booking lifecycle: create, reschedule, cancel, status changes.

Safety properties:
  * tenant isolation: every lookup is filtered by company_id;
  * ownership: client-initiated changes require booking.client_id == actor client;
  * no double booking: availability re-check + Postgres exclusion constraint (race-proof);
  * idempotency: (company_id, idempotency_key) returns the original booking on retries;
  * side effects (emails, calendar) are enqueued as jobs in the same transaction.
"""

import uuid
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..jobs.queue import enqueue
from ..models import Booking, BookingStatus, Branch, Client, Company, Professional
from ..security import booking_code
from .availability import AvailabilityQuery, branch_tz, find_slots, get_active_service, price_for
from .availability_engine import Slot
from .errors import Conflict, DomainError, Forbidden, NotFound
from .notifications import notify_booking
from .timeutil import format_local, format_price, utcnow

Actor = Literal["client", "admin"]


class SlotUnavailable(Conflict):
    def __init__(self, alternatives: list[Slot], tz: ZoneInfo | None = None):
        super().__init__(
            "slot_unavailable",
            "Ese horario ya no está disponible",
            details={"alternatives": [slot_to_dict(s, tz) for s in alternatives]},
        )


def slot_to_dict(s: Slot, tz: ZoneInfo | None = None) -> dict:
    return {
        "starts_at": s.starts_at.isoformat(),
        "ends_at": s.ends_at.isoformat(),
        "label": format_local(s.starts_at, tz) if tz else s.starts_at.isoformat(),
        "professional_id": s.professional_id,
        "professional_name": s.professional_name,
        "branch_id": s.branch_id,
    }


async def load_booking(
    session: AsyncSession,
    company: Company,
    *,
    booking_id: uuid.UUID | None = None,
    code: str | None = None,
    for_update: bool = False,
) -> Booking:
    stmt = select(Booking).where(Booking.company_id == company.id)
    if booking_id:
        stmt = stmt.where(Booking.id == booking_id)
    elif code:
        stmt = stmt.where(Booking.code == code.strip().upper())
    else:
        raise DomainError("missing_identifier", "Indica el id o código de la reserva")
    if for_update:
        stmt = stmt.with_for_update()
    booking = (await session.execute(stmt)).scalar_one_or_none()
    if not booking:
        raise NotFound("booking_not_found", "Reserva no encontrada")
    return booking


def _check_owner(booking: Booking, actor: Actor, client_id: uuid.UUID | None) -> None:
    if actor == "client" and booking.client_id != client_id:
        # Same message as not-found: do not reveal that the code exists for someone else.
        raise NotFound("booking_not_found", "Reserva no encontrada")


async def _alternatives(
    session, company, service_id, starts_at: datetime, tz, branch_id, professional_id, exclude=None
):
    day = starts_at.astimezone(tz).date()
    slots = await find_slots(
        session,
        company,
        AvailabilityQuery(
            service_id=service_id,
            date_from=day,
            date_to=day + timedelta(days=3),
            branch_id=branch_id,
            professional_id=professional_id,
            exclude_booking_id=exclude,
        ),
    )
    seen, out = set(), []
    for s in sorted(slots, key=lambda s: abs((s.starts_at - starts_at).total_seconds())):
        if s.starts_at not in seen:
            seen.add(s.starts_at)
            out.append(s)
        if len(out) == 5:
            break
    return sorted(out, key=lambda s: s.starts_at)


async def _pick_slot(session, company, service, starts_at, branch_id, professional_id, exclude=None) -> Slot:
    if starts_at.tzinfo is None:
        raise DomainError("naive_datetime", "starts_at debe incluir zona horaria (ISO 8601 con offset)")
    # Check the local day of every candidate branch (branches may be in different time zones).
    days = {starts_at.date() - timedelta(days=1), starts_at.date(), starts_at.date() + timedelta(days=1)}
    slots = await find_slots(
        session,
        company,
        AvailabilityQuery(
            service_id=service.id,
            date_from=min(days),
            date_to=max(days),
            branch_id=branch_id,
            professional_id=professional_id,
            exclude_booking_id=exclude,
        ),
    )
    matching = [s for s in slots if s.starts_at == starts_at]
    if not matching:
        branch = await session.get(Branch, branch_id) if branch_id else None
        tz = branch_tz(branch, company) if branch else ZoneInfo(company.timezone)
        raise SlotUnavailable(
            await _alternatives(session, company, service.id, starts_at, tz, branch_id, professional_id, exclude), tz
        )
    return matching[0]


async def _insert_or_conflict(session: AsyncSession, booking: Booking) -> None:
    try:
        async with session.begin_nested():
            session.add(booking)
            await session.flush()
    except IntegrityError as exc:
        if "ex_bookings_no_overlap" in str(exc.orig):
            raise SlotUnavailable([]) from exc
        raise


async def _enqueue_calendar(session, company: Company, booking: Booking, action: str, professional_id=None):
    await enqueue(
        session,
        f"calendar.{action}",
        {
            "booking_id": str(booking.id),
            "professional_id": str(professional_id or booking.professional_id),
            "event_id": booking.calendar_event_id,
        },
        company_id=company.id,
    )


async def create_booking(
    session: AsyncSession,
    company: Company,
    *,
    client: Client,
    service_id: uuid.UUID,
    starts_at: datetime,
    channel: str,
    branch_id: uuid.UUID | None = None,
    professional_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    notes: str | None = None,
    actor: Actor = "client",
) -> Booking:
    if client.company_id != company.id:
        raise Forbidden("cross_tenant", "Cliente no pertenece a la empresa")
    if idempotency_key:
        existing = (
            await session.execute(
                select(Booking).where(Booking.company_id == company.id, Booking.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()
        if existing:
            if existing.client_id != client.id:
                raise Conflict("idempotency_key_reused", "Clave de idempotencia ya usada")
            return existing

    if not client.full_name:
        raise DomainError(
            "client_profile_incomplete", "Falta el nombre del cliente", details={"missing": ["full_name"]}
        )
    if company.require_client_email and not client.email and actor == "client":
        raise DomainError("client_profile_incomplete", "Falta el email del cliente", details={"missing": ["email"]})

    if actor == "client":
        active = await session.scalar(
            select(func.count())
            .select_from(Booking)
            .where(
                Booking.client_id == client.id, Booking.status == BookingStatus.CONFIRMED, Booking.starts_at > utcnow()
            )
        )
        if active >= company.max_active_bookings_per_client:
            raise Conflict(
                "too_many_active_bookings",
                f"Ya tienes {active} reservas activas (máximo {company.max_active_bookings_per_client})",
            )

    service = await get_active_service(session, company, service_id)
    slot = await _pick_slot(session, company, service, starts_at, branch_id, professional_id)
    professional = await session.get(Professional, uuid.UUID(slot.professional_id))
    booking = Booking(
        company_id=company.id,
        branch_id=professional.branch_id,
        code=booking_code(),
        client_id=client.id,
        service_id=service.id,
        professional_id=professional.id,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        blocked_until=slot.ends_at + timedelta(minutes=service.buffer_minutes),
        status=BookingStatus.CONFIRMED,
        channel=channel,
        price=price_for(service, professional),
        currency=company.currency,
        idempotency_key=idempotency_key,
        notes=notes,
    )
    await _insert_or_conflict(session, booking)
    await session.refresh(booking, ["client", "service", "professional", "branch"])
    await notify_booking(session, company, booking, "confirmed")
    await _enqueue_calendar(session, company, booking, "upsert")
    return booking


def _within_policy_window(company: Company, booking: Booking, now: datetime) -> bool:
    return booking.starts_at - now >= timedelta(hours=company.cancel_min_hours)


async def reschedule_booking(
    session: AsyncSession,
    company: Company,
    booking: Booking,
    *,
    starts_at: datetime,
    professional_id: uuid.UUID | None = None,
    actor: Actor = "client",
    client_id: uuid.UUID | None = None,
) -> Booking:
    _check_owner(booking, actor, client_id)
    now = utcnow()
    if booking.status != BookingStatus.CONFIRMED or booking.starts_at <= now:
        raise Conflict("not_reschedulable", "Solo se pueden reprogramar reservas confirmadas y futuras")
    if actor == "client" and not _within_policy_window(company, booking, now):
        raise Conflict(
            "late_change_not_allowed",
            f"Los cambios deben hacerse con al menos {company.cancel_min_hours} h de anticipación. "
            "Te puedo derivar con una persona del equipo.",
        )
    service = await get_active_service(session, company, booking.service_id)
    target_prof = professional_id or booking.professional_id
    slot = await _pick_slot(session, company, service, starts_at, booking.branch_id, target_prof, exclude=booking.id)

    old_prof_id, old_start = booking.professional_id, booking.starts_at
    new_prof = await session.get(Professional, uuid.UUID(slot.professional_id))
    try:
        async with session.begin_nested():
            booking.starts_at = slot.starts_at
            booking.ends_at = slot.ends_at
            booking.blocked_until = slot.ends_at + timedelta(minutes=service.buffer_minutes)
            booking.professional_id = new_prof.id
            booking.branch_id = new_prof.branch_id
            booking.calendar_sequence += 1
            await session.flush()
    except IntegrityError as exc:
        if "ex_bookings_no_overlap" in str(exc.orig):
            raise SlotUnavailable([]) from exc
        raise
    await session.refresh(booking, ["professional", "branch", "service", "client"])
    tz = branch_tz(booking.branch, company)
    note = f"Horario anterior: {format_local(old_start, tz)}."
    if old_prof_id != booking.professional_id:
        old_prof = await session.get(Professional, old_prof_id)
        await _enqueue_calendar(session, company, booking, "delete", professional_id=old_prof_id)
        booking.calendar_event_id = None
        await notify_booking(session, company, booking, "rescheduled", extra_paragraph=note, recipients=("client",))
        await notify_booking(session, company, booking, "assigned", include_admin=False, recipients=("professional",))
        if old_prof and old_prof.email:
            reassigned = f"La reserva {booking.code} ({format_local(old_start, tz)}) fue reasignada a otra profesional."
            await enqueue(
                session,
                "email.send",
                {
                    "to": old_prof.email,
                    "subject": f"Reserva {booking.code} reasignada · {company.name}",
                    "html": f"<p>{reassigned}</p>",
                    "text": reassigned,
                    "from_name": company.name,
                    "reply_to": company.contact_email,
                    "ics": None,
                    "meta": {"booking_id": str(booking.id), "event": "unassigned", "audience": "professional"},
                },
                company_id=company.id,
            )
    else:
        await notify_booking(session, company, booking, "rescheduled", extra_paragraph=note)
    await _enqueue_calendar(session, company, booking, "upsert")
    return booking


async def cancel_booking(
    session: AsyncSession,
    company: Company,
    booking: Booking,
    *,
    actor: Actor = "client",
    client_id: uuid.UUID | None = None,
    reason: str | None = None,
    waive_fee: bool = False,
) -> Booking:
    _check_owner(booking, actor, client_id)
    now = utcnow()
    if booking.status != BookingStatus.CONFIRMED or booking.starts_at <= now:
        raise Conflict("not_cancellable", "Solo se pueden cancelar reservas confirmadas y futuras")
    late = not _within_policy_window(company, booking, now)
    fee = 0
    if late and actor == "client" and not waive_fee:
        fee = booking.price * company.late_cancel_fee_pct // 100
    booking.status = BookingStatus.CANCELLED
    booking.cancelled_at = now
    booking.cancelled_by = actor
    booking.cancel_reason = (reason or "")[:300] or None
    booking.late_cancellation = late
    booking.cancellation_fee = fee
    booking.calendar_sequence += 1
    await session.flush()
    extra = None
    if fee:
        extra = (
            f"La cancelación se realizó con menos de {company.cancel_min_hours} h de anticipación; "
            f"aplica un cargo de {format_price(fee, booking.currency)} según nuestra política."
        )
    await notify_booking(session, company, booking, "cancelled", extra_paragraph=extra)
    await _enqueue_calendar(session, company, booking, "delete")
    return booking


async def set_status(session: AsyncSession, company: Company, booking: Booking, status: BookingStatus) -> Booking:
    if status not in (BookingStatus.COMPLETED, BookingStatus.NO_SHOW):
        raise DomainError("invalid_status", "Usa cancelar/reprogramar para otros cambios")
    if booking.status not in (BookingStatus.CONFIRMED, BookingStatus.COMPLETED, BookingStatus.NO_SHOW):
        raise Conflict("invalid_transition", "La reserva está cancelada")
    if booking.starts_at > utcnow():
        raise Conflict("future_booking", "No se puede marcar una reserva futura")
    booking.status = status
    await session.flush()
    return booking
