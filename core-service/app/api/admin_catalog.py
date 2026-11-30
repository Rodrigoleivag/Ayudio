"""Admin: services, professionals (staff), schedules, exceptional hours / blocks, FAQs."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..jobs.queue import enqueue
from ..models import (
    ExceptionKind,
    Faq,
    Professional,
    ProfessionalService,
    ScheduleException,
    Service,
    StaffSchedule,
)
from ..schemas.admin import (
    ExceptionCreate,
    ExceptionOut,
    FaqIn,
    FaqOut,
    FaqUpdate,
    ProfessionalCreate,
    ProfessionalServiceIn,
    ProfessionalUpdate,
    ServiceCreate,
    ServiceOut,
    ServiceUpdate,
)
from ..schemas.common import TimeRange
from ..services.availability import branch_tz
from .common import catalog_changed, get_branch, owned
from .deps import AdminContext, get_admin_context
from .serializers import professional_out

router = APIRouter(prefix="/admin", tags=["admin: catalog & staff"])


# ---------------------------------------------------------------- services
@router.get("/services", response_model=list[ServiceOut])
async def list_services(
    include_inactive: bool = False,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(Service).where(Service.company_id == ctx.company.id).order_by(Service.category, Service.name)
    if not include_inactive:
        stmt = stmt.where(Service.active.is_(True))
    return (await session.execute(stmt)).scalars().all()


@router.post("/services", response_model=ServiceOut, status_code=201)
async def create_service(
    data: ServiceCreate, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    svc = Service(company_id=ctx.company.id, **data.model_dump())
    try:
        async with session.begin_nested():
            session.add(svc)
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Ya existe un servicio con ese nombre") from exc
    await catalog_changed(session, ctx.company.id)
    return svc


@router.patch("/services/{service_id}", response_model=ServiceOut)
async def update_service(
    service_id: uuid.UUID,
    data: ServiceUpdate,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    ctx.ensure_company_admin()
    svc = await owned(session, Service, service_id, ctx.company, "Service")
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(svc, k, v)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Ya existe un servicio con ese nombre") from exc
    await catalog_changed(session, ctx.company.id)
    return svc


# ---------------------------------------------------------------- professionals
async def _set_services(session, ctx: AdminContext, prof: Professional, items: list[ProfessionalServiceIn]):
    ids = {i.service_id for i in items}
    if ids:
        found = set(
            (
                await session.execute(
                    select(Service.id).where(Service.company_id == ctx.company.id, Service.id.in_(ids))
                )
            ).scalars()
        )
        if found != ids:
            raise HTTPException(422, "Algún servicio no pertenece a la empresa")
    prof.service_links = [ProfessionalService(service_id=i.service_id, price_override=i.price_override) for i in items]


def _set_schedule(prof: Professional, items: list[TimeRange]):
    prof.schedule = [StaffSchedule(weekday=i.weekday, starts_at=i.start, ends_at=i.end) for i in items]


async def _import_calendar(session, ctx: AdminContext) -> None:
    if ctx.company.calendar_credentials_encrypted:
        await enqueue(
            session,
            "calendar.pull_busy",
            {"company_id": str(ctx.company.id)},
            company_id=ctx.company.id,
            dedupe_key=f"calendar.pull_busy:{ctx.company.id}",
        )


@router.get("/professionals")
async def list_professionals(
    branch_id: uuid.UUID | None = None,
    include_inactive: bool = False,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(Professional).where(Professional.company_id == ctx.company.id).order_by(Professional.full_name)
    scope = ctx.branch_scope or branch_id
    if scope:
        stmt = stmt.where(Professional.branch_id == scope)
    if not include_inactive:
        stmt = stmt.where(Professional.active.is_(True))
    return [professional_out(p) for p in (await session.execute(stmt)).scalars()]


@router.post("/professionals", status_code=201)
async def create_professional(
    data: ProfessionalCreate, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_branch(data.branch_id)
    await get_branch(session, ctx.company, data.branch_id)
    prof = Professional(company_id=ctx.company.id, **data.model_dump(exclude={"services", "schedule"}))
    prof.service_links, prof.schedule = [], []
    session.add(prof)
    await session.flush()
    await _set_services(session, ctx, prof, data.services)
    _set_schedule(prof, data.schedule)
    await session.flush()
    await catalog_changed(session, ctx.company.id)
    return professional_out(prof)


async def _prof(session, ctx: AdminContext, professional_id: uuid.UUID) -> Professional:
    prof = await owned(session, Professional, professional_id, ctx.company, "Professional")
    ctx.ensure_branch(prof.branch_id)
    return prof


@router.get("/professionals/{professional_id}")
async def get_professional(
    professional_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    return professional_out(await _prof(session, ctx, professional_id))


@router.patch("/professionals/{professional_id}")
async def update_professional(
    professional_id: uuid.UUID,
    data: ProfessionalUpdate,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    prof = await _prof(session, ctx, professional_id)
    upd = data.model_dump(exclude_unset=True)
    if "branch_id" in upd:
        ctx.ensure_branch(upd["branch_id"])
        await get_branch(session, ctx.company, upd["branch_id"])
    for k, v in upd.items():
        setattr(prof, k, v)
    if "google_calendar_id" in upd:
        await _import_calendar(session, ctx)
    await catalog_changed(session, ctx.company.id)
    return professional_out(prof)


@router.put("/professionals/{professional_id}/schedule")
async def replace_schedule(
    professional_id: uuid.UUID,
    items: list[TimeRange],
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    prof = await _prof(session, ctx, professional_id)
    _set_schedule(prof, items)
    await session.flush()
    await catalog_changed(session, ctx.company.id)
    return professional_out(prof)


@router.put("/professionals/{professional_id}/services")
async def replace_services(
    professional_id: uuid.UUID,
    items: list[ProfessionalServiceIn],
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    prof = await _prof(session, ctx, professional_id)
    await _set_services(session, ctx, prof, items)
    await session.flush()
    await catalog_changed(session, ctx.company.id)
    return professional_out(prof)


# ---------------------------------------------------------------- exceptions (blocks / extra hours)
@router.get("/exceptions", response_model=list[ExceptionOut])
async def list_exceptions(
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    branch_id: uuid.UUID | None = None,
    professional_id: uuid.UUID | None = None,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    stmt = (
        select(ScheduleException)
        .where(ScheduleException.company_id == ctx.company.id)
        .order_by(ScheduleException.starts_at)
    )
    scope = ctx.branch_scope or branch_id
    if scope:
        stmt = stmt.where(ScheduleException.branch_id == scope)
    if professional_id:
        stmt = stmt.where(ScheduleException.professional_id == professional_id)
    if date_from:
        stmt = stmt.where(ScheduleException.ends_at > date_from)
    if date_to:
        stmt = stmt.where(ScheduleException.starts_at < date_to)
    return (await session.execute(stmt)).scalars().all()


@router.post("/exceptions", response_model=ExceptionOut, status_code=201)
async def create_exception(
    data: ExceptionCreate, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_branch(data.branch_id)
    branch = await get_branch(session, ctx.company, data.branch_id)
    tz = branch_tz(branch, ctx.company)
    # Values from a form (no offset) are local wall-clock times of the branch.
    data.starts_at = data.starts_at if data.starts_at.tzinfo else data.starts_at.replace(tzinfo=tz)
    data.ends_at = data.ends_at if data.ends_at.tzinfo else data.ends_at.replace(tzinfo=tz)
    if data.starts_at >= data.ends_at:
        raise HTTPException(422, "ends_at debe ser posterior a starts_at")
    if data.professional_id:
        prof = await owned(session, Professional, data.professional_id, ctx.company, "Professional")
        if prof.branch_id != data.branch_id:
            raise HTTPException(422, "La profesional no pertenece a esa sucursal")
    elif data.kind == "extra":
        raise HTTPException(422, "Horas extra requieren professional_id")
    exc = ScheduleException(
        company_id=ctx.company.id,
        branch_id=data.branch_id,
        professional_id=data.professional_id,
        kind=ExceptionKind(data.kind),
        starts_at=data.starts_at,
        ends_at=data.ends_at,
        reason=data.reason,
    )
    session.add(exc)
    await session.flush()
    return exc


@router.delete("/exceptions/{exception_id}", status_code=204)
async def delete_exception(
    exception_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    exc = await owned(session, ScheduleException, exception_id, ctx.company, "Exception")
    ctx.ensure_branch(exc.branch_id)
    if exc.source == "google":
        raise HTTPException(409, "Este bloqueo viene de Google Calendar: elimínalo en el calendario de la profesional")
    await session.delete(exc)


# ---------------------------------------------------------------- FAQs
@router.get("/faqs", response_model=list[FaqOut])
async def list_faqs(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    return (
        (
            await session.execute(
                select(Faq).where(Faq.company_id == ctx.company.id).order_by(Faq.position, Faq.question)
            )
        )
        .scalars()
        .all()
    )


@router.post("/faqs", response_model=FaqOut, status_code=201)
async def create_faq(
    data: FaqIn, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    faq = Faq(company_id=ctx.company.id, **data.model_dump())
    session.add(faq)
    await session.flush()
    await catalog_changed(session, ctx.company.id)
    return faq


@router.patch("/faqs/{faq_id}", response_model=FaqOut)
async def update_faq(
    faq_id: uuid.UUID,
    data: FaqUpdate,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    ctx.ensure_company_admin()
    faq = await owned(session, Faq, faq_id, ctx.company, "FAQ")
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(faq, k, v)
    await catalog_changed(session, ctx.company.id)
    return faq


@router.delete("/faqs/{faq_id}", status_code=204)
async def delete_faq(
    faq_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    await session.delete(await owned(session, Faq, faq_id, ctx.company, "FAQ"))
    await catalog_changed(session, ctx.company.id)
