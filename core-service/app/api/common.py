"""Helpers shared by routers."""

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..jobs.queue import enqueue
from ..models import Branch, Company


async def catalog_changed(session: AsyncSession, company_id: uuid.UUID) -> None:
    """Any change to catalog data (services, prices, staff, hours, FAQs, policies) rebuilds the
    knowledge-base catalog chunks and re-checks uploaded documents for contradictions."""
    await enqueue(
        session,
        "knowledge.catalog_sync",
        {"company_id": str(company_id)},
        company_id=company_id,
        dedupe_key=f"catalog_sync:{company_id}",
    )


async def get_branch(session: AsyncSession, company: Company, branch_id: uuid.UUID) -> Branch:
    b = await session.get(Branch, branch_id)
    if not b or b.company_id != company.id:
        raise HTTPException(404, "Branch not found")
    return b


async def owned(session: AsyncSession, model, obj_id: uuid.UUID, company: Company, label: str):
    obj = await session.get(model, obj_id)
    if not obj or obj.company_id != company.id:
        raise HTTPException(404, f"{label} not found")
    return obj


async def list_branches(session: AsyncSession, company: Company) -> dict[uuid.UUID, Branch]:
    rows = (await session.execute(select(Branch).where(Branch.company_id == company.id))).scalars()
    return {b.id: b for b in rows}
