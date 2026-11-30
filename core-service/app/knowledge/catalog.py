"""Projects the database (source of truth) into knowledge chunks, so semantic search always contains
the current catalog: services, prices, durations, staff, branches, hours, policies and FAQs."""

import uuid
from collections import defaultdict

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Branch,
    ChunkSource,
    Company,
    Faq,
    KnowledgeChunk,
    Professional,
    ProfessionalService,
    Service,
)
from ..services.timeutil import WEEKDAYS_ES, format_price, format_price_range
from .chunking import Chunk


def _hours(branch: Branch) -> str:
    by_day = defaultdict(list)
    for h in branch.hours:
        by_day[h.weekday].append(f"{h.opens_at:%H:%M} a {h.closes_at:%H:%M}")
    return "; ".join(f"{WEEKDAYS_ES[d]} {' y '.join(v)}" for d, v in sorted(by_day.items())) or "sin horario publicado"


async def build_catalog_chunks(session: AsyncSession, company: Company) -> list[tuple[Chunk, uuid.UUID | None, str]]:
    """Returns (chunk, branch_id, source_ref)."""
    cur = company.currency
    branches = {
        b.id: b
        for b in (
            await session.execute(select(Branch).where(Branch.company_id == company.id, Branch.active.is_(True)))
        ).scalars()
    }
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
    pros = (
        (
            await session.execute(
                select(Professional).where(Professional.company_id == company.id, Professional.active.is_(True))
            )
        )
        .scalars()
        .all()
    )
    pros = [p for p in pros if p.branch_id in branches]
    out: list[tuple[Chunk, uuid.UUID | None, str]] = []

    for s in services:
        doers = [(p, link) for p in pros for link in p.service_links if link.service_id == s.id]
        if not doers:
            continue
        who = "; ".join(
            f"{p.full_name} ({branches[p.branch_id].name}, "
            f"{format_price(link.price_override if link.price_override is not None else s.price, cur)})"
            for p, link in doers
        )
        where = ", ".join(sorted({branches[p.branch_id].name for p, _ in doers}))
        prices = sorted({link.price_override if link.price_override is not None else s.price for _, link in doers})
        price = format_price_range(prices, cur) + ("" if len(prices) == 1 else " según profesional")
        text = (
            f"Servicio: {s.name} (categoría {s.category}). Duración: {s.duration_minutes} minutos. " f"Precio: {price}."
        )
        if s.description:
            text += f" Descripción: {s.description}"
        text += f"\nLo realizan: {who}. Disponible en: {where}."
        out.append(
            (Chunk(text, {"type": "service", "service_id": str(s.id), "category": s.category}), None, f"service:{s.id}")
        )

    for b in branches.values():
        text = f"Sucursal {b.name} de {company.name}: {b.address or 'dirección no publicada'}"
        text += f", {b.city}." if b.city else "."
        text += f" Horario de atención: {_hours(b)}."
        if b.phone:
            text += f" Teléfono: {b.phone}."
        if b.directions:
            text += f" Cómo llegar: {b.directions}"
        team = [p for p in pros if p.branch_id == b.id]
        if team:
            text += (
                "\nEquipo: "
                + "; ".join(
                    f"{p.full_name}"
                    + (f" ({p.role_title})" if p.role_title else "")
                    + (f", especialidades: {p.specialties}" if p.specialties else "")
                    for p in team
                )
                + "."
            )
        out.append((Chunk(text, {"type": "branch", "branch_id": str(b.id)}), b.id, f"branch:{b.id}"))

    policy = (
        f"Políticas de {company.name}: se puede cancelar o reprogramar sin costo hasta {company.cancel_min_hours} "
        f"horas antes de la cita. Las cancelaciones con menos anticipación tienen un cargo de "
        f"{company.late_cancel_fee_pct}% del valor del servicio. Las reservas se pueden hacer con hasta "
        f"{company.booking_horizon_days} días de anticipación. Los pagos se realizan en el local."
    )
    contact = ", ".join(x for x in [company.contact_phone, company.contact_email, company.website] if x)
    if contact:
        policy += f" Contacto: {contact}."
    if company.description:
        policy = f"{company.name}: {company.description}\n" + policy
    out.append((Chunk(policy, {"type": "policies"}), None, "company:policies"))

    for f in (
        await session.execute(
            select(Faq).where(Faq.company_id == company.id, Faq.active.is_(True)).order_by(Faq.position)
        )
    ).scalars():
        out.append(
            (Chunk(f"Pregunta frecuente: {f.question}\nRespuesta: {f.answer}", {"type": "faq"}), None, f"faq:{f.id}")
        )
    return out


async def catalog_facts(session: AsyncSession, company_id: uuid.UUID) -> list[dict]:
    """Per-service facts used to validate uploaded documents."""
    services = (
        (await session.execute(select(Service).where(Service.company_id == company_id, Service.active.is_(True))))
        .scalars()
        .all()
    )
    overrides = defaultdict(set)
    for sid, price in (
        await session.execute(
            select(ProfessionalService.service_id, ProfessionalService.price_override)
            .join(Professional, Professional.id == ProfessionalService.professional_id)
            .where(
                Professional.company_id == company_id,
                Professional.active.is_(True),
                ProfessionalService.price_override.is_not(None),
            )
        )
    ).all():
        overrides[sid].add(price)
    return [
        {
            "id": s.id,
            "name": s.name,
            "price": s.price,
            "allowed_prices": {s.price} | overrides[s.id],
            "duration": s.duration_minutes,
        }
        for s in services
    ]


async def replace_catalog_chunks(session: AsyncSession, company: Company, embedder) -> int:
    from .store import insert_chunks

    items = await build_catalog_chunks(session, company)
    await session.execute(
        delete(KnowledgeChunk).where(
            KnowledgeChunk.company_id == company.id, KnowledgeChunk.source == ChunkSource.CATALOG
        )
    )
    await insert_chunks(session, company.id, None, ChunkSource.CATALOG, items, embedder)
    return len(items)
