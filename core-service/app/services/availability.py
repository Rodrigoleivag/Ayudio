"""Availability: loads schedule data from the database and delegates to the pure engine."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Booking,
    BookingStatus,
    Branch,
    Company,
    ExceptionKind,
    Professional,
    ProfessionalService,
    ScheduleException,
    Service,
)
from .availability_engine import BranchInput, ProfessionalInput, Slot, compute_slots
from .errors import DomainError, NotFound
from .timeutil import utcnow


def branch_tz(branch: Branch, company: Company) -> ZoneInfo:
    return ZoneInfo(branch.timezone or company.timezone)


@dataclass
class AvailabilityQuery:
    service_id: uuid.UUID
    date_from: date
    date_to: date
    branch_id: uuid.UUID | None = None
    professional_id: uuid.UUID | None = None
    exclude_booking_id: uuid.UUID | None = None  # when rescheduling, ignore the booking being moved


async def get_active_service(session: AsyncSession, company: Company, service_id: uuid.UUID) -> Service:
    svc = await session.get(Service, service_id)
    if not svc or svc.company_id != company.id or not svc.active:
        raise NotFound("service_not_found", "Servicio no encontrado o inactivo")
    return svc


async def find_slots(
    session: AsyncSession, company: Company, q: AvailabilityQuery, *, now: datetime | None = None
) -> list[Slot]:
    now = now or utcnow()
    if q.date_to < q.date_from:
        raise DomainError("invalid_range", "La fecha final debe ser posterior a la inicial")
    if (q.date_to - q.date_from).days > 31:
        raise DomainError("range_too_large", "Consulta como máximo 31 días a la vez")
    service = await get_active_service(session, company, q.service_id)

    stmt = (
        select(Professional)
        .join(ProfessionalService, ProfessionalService.professional_id == Professional.id)
        .join(Branch, Branch.id == Professional.branch_id)
        .where(
            Professional.company_id == company.id,
            Professional.active.is_(True),
            Branch.active.is_(True),
            ProfessionalService.service_id == service.id,
        )
        .order_by(Professional.full_name)
    )
    if q.branch_id:
        stmt = stmt.where(Professional.branch_id == q.branch_id)
    if q.professional_id:
        stmt = stmt.where(Professional.id == q.professional_id)
    professionals = list((await session.execute(stmt)).scalars().unique())
    if not professionals:
        return []

    branch_ids = {p.branch_id for p in professionals}
    branches = {b.id: b for b in (await session.execute(select(Branch).where(Branch.id.in_(branch_ids)))).scalars()}
    # Query window in UTC with a one-day margin on each side for timezone offsets.
    win_start = datetime.combine(q.date_from - timedelta(days=1), datetime.min.time()).replace(tzinfo=ZoneInfo("UTC"))
    win_end = datetime.combine(q.date_to + timedelta(days=2), datetime.min.time()).replace(tzinfo=ZoneInfo("UTC"))

    exceptions = list(
        (
            await session.execute(
                select(ScheduleException).where(
                    ScheduleException.company_id == company.id,
                    ScheduleException.branch_id.in_(branch_ids),
                    ScheduleException.starts_at < win_end,
                    ScheduleException.ends_at > win_start,
                )
            )
        ).scalars()
    )
    prof_ids = [p.id for p in professionals]
    bq = select(Booking).where(
        Booking.professional_id.in_(prof_ids),
        Booking.status == BookingStatus.CONFIRMED,
        Booking.starts_at < win_end,
        Booking.blocked_until > win_start,
    )
    if q.exclude_booking_id:
        bq = bq.where(Booking.id != q.exclude_booking_id)
    bookings = list((await session.execute(bq)).scalars())

    branch_inputs: dict[str, BranchInput] = {}
    for bid, b in branches.items():
        weekly: dict[int, list] = {}
        for h in b.hours:
            weekly.setdefault(h.weekday, []).append((h.opens_at, h.closes_at))
        branch_inputs[str(bid)] = BranchInput(
            id=str(bid),
            tz=branch_tz(b, company),
            weekly=weekly,
            blocks=[
                (e.starts_at, e.ends_at)
                for e in exceptions
                if e.branch_id == bid and e.professional_id is None and e.kind == ExceptionKind.BLOCK
            ],
        )
    prof_inputs = []
    for p in professionals:
        weekly = {}
        for s in p.schedule:
            weekly.setdefault(s.weekday, []).append((s.starts_at, s.ends_at))
        prof_inputs.append(
            ProfessionalInput(
                id=str(p.id),
                name=p.full_name,
                branch_id=str(p.branch_id),
                weekly=weekly,
                extras=[
                    (e.starts_at, e.ends_at)
                    for e in exceptions
                    if e.professional_id == p.id and e.kind == ExceptionKind.EXTRA
                ],
                blocks=[
                    (e.starts_at, e.ends_at)
                    for e in exceptions
                    if e.professional_id == p.id and e.kind == ExceptionKind.BLOCK
                ],
                busy=[(bk.starts_at, bk.blocked_until) for bk in bookings if bk.professional_id == p.id],
            )
        )

    return compute_slots(
        branches=branch_inputs,
        professionals=prof_inputs,
        date_from=q.date_from,
        date_to=q.date_to,
        duration=timedelta(minutes=service.duration_minutes),
        buffer=timedelta(minutes=service.buffer_minutes),
        grid_minutes=company.slot_grid_minutes,
        earliest=now + timedelta(minutes=company.min_booking_notice_minutes),
        latest=now + timedelta(days=company.booking_horizon_days),
    )


def price_for(service: Service, professional: Professional) -> int:
    for link in professional.service_links:
        if link.service_id == service.id and link.price_override is not None:
            return link.price_override
    return service.price
