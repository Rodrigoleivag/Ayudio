"""Demo data: `python -m app.seed` (idempotent).

Creates a platform admin and two tenants so multi-company behaviour can be seen end to end:
  * "bella"  – Bella Estética, 2 branches, 4 professionals, full catalog (data migrated from the
               original landing content.json), FAQs.
  * "studio-nails" – a second, small tenant (isolation demo).
"""

import asyncio
import os
from datetime import time

from sqlalchemy import select

from .api.common import catalog_changed
from .db import session_scope
from .logging import configure_logging, get_logger
from .models import (
    Branch,
    BranchHours,
    Channel,
    ChannelConfig,
    Company,
    Faq,
    Professional,
    ProfessionalService,
    Service,
    StaffSchedule,
    User,
    UserRole,
)
from .security import hash_password

log = get_logger(__name__)

BELLA_SERVICES = [
    # name, category, minutes, buffer, price, description
    ("Masaje Relajante 60 min", "Masajes", 60, 10, 35000, "Masaje suave con aromaterapia para relajación profunda."),
    ("Masaje Descontracturante 60 min", "Masajes", 60, 10, 40000, "Presión profunda para liberar contracturas."),
    ("Drenaje Linfático 60 min", "Masajes", 60, 10, 45000, "Técnica suave que estimula el sistema linfático."),
    ("Piedras Calientes 75 min", "Masajes", 75, 15, 50000, "Masaje con piedras volcánicas calientes."),
    ("Lavado + Hidratación", "Lavados y Tratamientos", 45, 5, 25000, "Lavado profundo con mascarilla hidratante."),
    ("Tratamiento Keratina", "Lavados y Tratamientos", 120, 10, 80000, "Alisado y nutrición con keratina."),
    ("Botox Capilar", "Lavados y Tratamientos", 90, 10, 65000, "Reconstrucción intensiva de la fibra capilar."),
    ("Reparación Profunda", "Lavados y Tratamientos", 60, 5, 35000, "Tratamiento reparador para cabello dañado."),
    ("Color Completo", "Teñidos y Color", 90, 15, 45000, "Coloración total con productos profesionales."),
    ("Mechas / Balayage", "Teñidos y Color", 150, 15, 70000, "Iluminación natural a mano alzada."),
    ("Tono Fantasía", "Teñidos y Color", 120, 15, 55000, "Colores vibrantes de fantasía."),
    ("Cobertura de Canas", "Teñidos y Color", 60, 10, 35000, "Cobertura uniforme de canas."),
    ("Manicure Clásica", "Uñas", 30, 5, 15000, "Limado, cutícula y esmaltado tradicional."),
    ("Esmaltado Semipermanente", "Uñas", 45, 5, 25000, "Esmaltado gel que dura 2 a 3 semanas."),
    ("Uñas de Gel", "Uñas", 90, 10, 40000, "Construcción de uñas en gel."),
    ("Pedicure Spa", "Uñas", 60, 10, 30000, "Pedicure completo con exfoliación e hidratación."),
    ("Depilación Cejas (hilo/cera)", "Otros Servicios", 15, 5, 10000, "Diseño y depilación de cejas."),
    ("Lifting de Pestañas", "Otros Servicios", 60, 5, 35000, "Curvatura natural de pestañas por 6 a 8 semanas."),
    ("Extensiones de Pestañas", "Otros Servicios", 90, 10, 55000, "Extensiones pelo a pelo."),
]

BELLA_FAQS = [
    (
        "¿Cómo agendo mi hora?",
        "Escríbenos por WhatsApp: nuestra asistente te muestra disponibilidad real y confirma tu reserva en minutos.",
    ),
    (
        "¿Qué medios de pago aceptan?",
        "Efectivo, transferencia y tarjetas de débito o crédito. El pago se realiza en el local el día de la cita; nunca pedimos pagos por chat.",
    ),
    (
        "¿Puedo cancelar o cambiar mi hora?",
        "Sí, sin costo hasta 24 horas antes. Con menos anticipación se cobra el 50% del servicio.",
    ),
    (
        "¿Cómo me preparo para un teñido?",
        "No laves tu cabello las 24 horas previas. Incluimos test de alergia sin costo.",
    ),
    ("¿Atienden hombres?", "Sí, en masajes y depilación de cejas."),
]

WEEKDAY_HOURS = [(wd, time(9), time(19)) for wd in range(5)] + [(5, time(9), time(14))]


async def _bella(session) -> None:
    company = Company(
        slug="bella",
        name="Bella Estética",
        tagline="Tu centro de estética de confianza",
        description="Especialistas en masajes, tratamientos capilares, color y uñas en un ambiente cálido.",
        contact_email="hola@bella.example",
        contact_phone="+56 2 2233 4455",
        instagram_url="https://instagram.com/bella",
        admin_notification_email="admin@bella.example",
        branding={"primary_color": "#db2777", "secondary_color": "#7c3aed", "gallery": []},
    )
    session.add(company)
    await session.flush()
    prov = Branch(
        company_id=company.id,
        name="Providencia",
        slug="providencia",
        address="Av. Providencia 1234",
        city="Santiago",
        phone="+56 2 2233 4455",
        directions="Metro Los Leones (L1).",
    )
    lc = Branch(
        company_id=company.id,
        name="Las Condes",
        slug="las-condes",
        address="Av. Apoquindo 4500",
        city="Santiago",
        phone="+56 2 2233 4466",
        directions="Metro Escuela Militar (L1).",
    )
    for b in (prov, lc):
        b.hours = [BranchHours(weekday=wd, opens_at=o, closes_at=c) for wd, o, c in WEEKDAY_HOURS]
        session.add(b)
    services = {}
    for name, cat, mins, buf, price, desc in BELLA_SERVICES:
        s = Service(
            company_id=company.id,
            name=name,
            category=cat,
            duration_minutes=mins,
            buffer_minutes=buf,
            price=price,
            description=desc,
        )
        session.add(s)
        services[name] = s
    await session.flush()

    def staff(branch, name, email, role, cats, days, start, end, overrides=None):
        p = Professional(
            company_id=company.id,
            branch_id=branch.id,
            full_name=name,
            email=email,
            phone="+56 9 5555 0000",
            role_title=role,
            specialties=", ".join(cats),
        )
        p.service_links = [
            ProfessionalService(service_id=s.id, price_override=(overrides or {}).get(s.name))
            for s in services.values()
            if s.category in cats
        ]
        p.schedule = [StaffSchedule(weekday=d, starts_at=start, ends_at=end) for d in days]
        session.add(p)

    staff(prov, "Carla Muñoz", "carla@bella.example", "Masoterapeuta", ["Masajes"], range(5), time(9), time(18))
    staff(
        prov,
        "Daniela Rojas",
        "daniela@bella.example",
        "Colorista senior",
        ["Teñidos y Color", "Lavados y Tratamientos"],
        range(6),
        time(10),
        time(19),
        overrides={"Mechas / Balayage": 80000},
    )
    staff(
        lc,
        "Fernanda Soto",
        "fernanda@bella.example",
        "Manicurista",
        ["Uñas", "Otros Servicios"],
        range(6),
        time(9),
        time(17),
    )
    staff(lc, "Camila Pérez", "camila@bella.example", "Masoterapeuta", ["Masajes"], [1, 2, 3, 4, 5], time(9), time(19))
    for i, (q, a) in enumerate(BELLA_FAQS):
        session.add(Faq(company_id=company.id, question=q, answer=a, position=i))
    session.add(
        ChannelConfig(company_id=company.id, channel=Channel.WHATSAPP, enabled=False, public_handle="+56912345678")
    )
    session.add(ChannelConfig(company_id=company.id, channel=Channel.TELEGRAM, enabled=False))
    session.add(
        User(
            company_id=company.id,
            email="admin@bella.example",
            full_name="Dueña Bella",
            password_hash=hash_password(os.getenv("SEED_PASSWORD", "cambiame-123")),
            role=UserRole.COMPANY_ADMIN,
        )
    )
    session.add(
        User(
            company_id=company.id,
            branch_id=lc.id,
            email="lascondes@bella.example",
            full_name="Encargada Las Condes",
            password_hash=hash_password(os.getenv("SEED_PASSWORD", "cambiame-123")),
            role=UserRole.BRANCH_MANAGER,
        )
    )
    await session.flush()
    await catalog_changed(session, company.id)


async def _studio(session) -> None:
    company = Company(
        slug="studio-nails",
        name="Studio Nails",
        tagline="Uñas perfectas",
        branding={"primary_color": "#0ea5e9", "secondary_color": "#f59e0b"},
    )
    session.add(company)
    await session.flush()
    b = Branch(company_id=company.id, name="Ñuñoa", slug="nunoa", address="Irarrázaval 3000", city="Santiago")
    b.hours = [BranchHours(weekday=wd, opens_at=time(10), closes_at=time(20)) for wd in range(6)]
    session.add(b)
    s = Service(company_id=company.id, name="Manicure Clásica", category="Uñas", duration_minutes=40, price=12000)
    session.add(s)
    await session.flush()
    p = Professional(company_id=company.id, branch_id=b.id, full_name="Paula Vidal", email="paula@studio.example")
    p.service_links = [ProfessionalService(service_id=s.id)]
    p.schedule = [StaffSchedule(weekday=wd, starts_at=time(10), ends_at=time(20)) for wd in range(6)]
    session.add(p)
    session.add(ChannelConfig(company_id=company.id, channel=Channel.WHATSAPP, enabled=False))
    session.add(ChannelConfig(company_id=company.id, channel=Channel.TELEGRAM, enabled=False))
    session.add(
        User(
            company_id=company.id,
            email="admin@studio.example",
            full_name="Dueña Studio",
            password_hash=hash_password(os.getenv("SEED_PASSWORD", "cambiame-123")),
            role=UserRole.COMPANY_ADMIN,
        )
    )
    await session.flush()
    await catalog_changed(session, company.id)


async def seed() -> None:
    async with session_scope() as session:
        if not await session.scalar(select(User.id).where(User.role == UserRole.PLATFORM_ADMIN).limit(1)):
            session.add(
                User(
                    email="platform@ayudio.example",
                    full_name="Ayudio Platform",
                    password_hash=hash_password(os.getenv("SEED_PASSWORD", "cambiame-123")),
                    role=UserRole.PLATFORM_ADMIN,
                )
            )
        for slug, fn in (("bella", _bella), ("studio-nails", _studio)):
            if await session.scalar(select(Company.id).where(Company.slug == slug)):
                log.info("seed_skip", company=slug)
                continue
            await fn(session)
            log.info("seed_created", company=slug)


if __name__ == "__main__":
    configure_logging()
    asyncio.run(seed())
