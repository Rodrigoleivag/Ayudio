"""Platform (vendor) administration: onboarding and managing companies (tenants)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import Branch, BranchHours, Channel, ChannelConfig, Company, User, UserRole
from ..schemas.admin import PlatformCompanyCreate, PlatformCompanyUpdate
from ..security import hash_password
from .common import catalog_changed
from .deps import require_roles
from .serializers import company_out

router = APIRouter(
    prefix="/platform", tags=["platform"], dependencies=[Depends(require_roles(UserRole.PLATFORM_ADMIN))]
)


async def create_company(session: AsyncSession, data: PlatformCompanyCreate) -> Company:
    fields = data.model_dump(exclude={"slug", "first_branch", "admin_email", "admin_full_name", "admin_password"})
    company = Company(slug=data.slug, **fields)
    session.add(company)
    await session.flush()
    fb = data.first_branch
    branch = Branch(company_id=company.id, **fb.model_dump(exclude={"hours"}))
    branch.hours = [BranchHours(weekday=h.weekday, opens_at=h.start, closes_at=h.end) for h in fb.hours]
    session.add(branch)
    session.add(
        User(
            company_id=company.id,
            email=data.admin_email.lower(),
            full_name=data.admin_full_name,
            password_hash=hash_password(data.admin_password),
            role=UserRole.COMPANY_ADMIN,
        )
    )
    # WhatsApp is the main channel: enabled by default (it still needs credentials to operate).
    session.add(ChannelConfig(company_id=company.id, channel=Channel.WHATSAPP, enabled=True))
    session.add(ChannelConfig(company_id=company.id, channel=Channel.TELEGRAM, enabled=False))
    await session.flush()
    await catalog_changed(session, company.id)
    return company


@router.post("/companies", status_code=201)
async def create(data: PlatformCompanyCreate, session: AsyncSession = Depends(get_db)):
    try:
        async with session.begin_nested():
            company = await create_company(session, data)
    except IntegrityError as exc:
        raise HTTPException(409, "Slug de empresa o email de administrador ya existe") from exc
    return company_out(company)


@router.get("/companies")
async def list_companies(session: AsyncSession = Depends(get_db)):
    rows = (await session.execute(select(Company).order_by(Company.name))).scalars().all()
    return [company_out(c) for c in rows]


@router.patch("/companies/{company_id}")
async def update_company(company_id: uuid.UUID, data: PlatformCompanyUpdate, session: AsyncSession = Depends(get_db)):
    company = await session.get(Company, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(company, k, v.model_dump() if hasattr(v, "model_dump") else v)
    await catalog_changed(session, company.id)
    return company_out(company)


@router.get("/stats")
async def platform_stats(session: AsyncSession = Depends(get_db)):
    return {"companies": await session.scalar(select(func.count()).select_from(Company))}
