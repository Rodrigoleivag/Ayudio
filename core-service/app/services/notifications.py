"""Booking notifications (emails with .ics) — enqueued as jobs inside the booking transaction."""

import html
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from ..jobs.queue import enqueue
from ..models import Booking, Company
from .availability import branch_tz
from .ics import build_ics
from .timeutil import format_local, format_price

Event = Literal["confirmed", "rescheduled", "cancelled", "reminder", "assigned", "unassigned"]

_TITLES = {
    ("client", "confirmed"): "Tu reserva está confirmada",
    ("client", "rescheduled"): "Tu reserva fue reprogramada",
    ("client", "cancelled"): "Tu reserva fue cancelada",
    ("client", "reminder"): "Recordatorio de tu reserva",
    ("professional", "confirmed"): "Nueva reserva asignada",
    ("professional", "assigned"): "Nueva reserva asignada",
    ("professional", "rescheduled"): "Reserva reprogramada",
    ("professional", "cancelled"): "Reserva cancelada",
    ("professional", "unassigned"): "Reserva reasignada a otra profesional",
    ("admin", "confirmed"): "Nueva reserva",
    ("admin", "rescheduled"): "Reserva reprogramada",
    ("admin", "cancelled"): "Reserva cancelada",
}


def _e(v: object) -> str:
    return html.escape(str(v)) if v is not None else ""


def _layout(company: Company, title: str, rows: list[tuple[str, str]], paragraphs: list[str]) -> str:
    primary = (company.branding or {}).get("primary_color", "#db2777")
    table = "".join(
        f'<tr><td style="padding:6px 0;font-weight:600">{_e(k)}</td><td style="padding:6px 0;text-align:right">{_e(v)}</td></tr>'
        for k, v in rows
    )
    paras = "".join(f"<p>{_e(p)}</p>" for p in paragraphs)
    return f"""<!DOCTYPE html><html lang="es"><body style="font-family:Arial,sans-serif;color:#333;max-width:600px;margin:0 auto;padding:16px">
<div style="background:{_e(primary)};color:#fff;padding:20px;border-radius:10px 10px 0 0"><h1 style="margin:0;font-size:22px">{_e(company.name)}</h1></div>
<div style="border:1px solid #eee;border-top:none;padding:20px;border-radius:0 0 10px 10px">
<h2 style="margin-top:0;color:{_e(primary)}">{_e(title)}</h2><table style="width:100%;border-collapse:collapse">{table}</table>{paras}
</div><p style="font-size:12px;color:#999;text-align:center">{_e(company.name)} · {_e(company.contact_phone or '')} · {_e(company.contact_email or '')}</p>
</body></html>"""


def _text(title: str, rows: list[tuple[str, str]], paragraphs: list[str]) -> str:
    return "\n".join([title, ""] + [f"{k}: {v}" for k, v in rows] + [""] + paragraphs)


def booking_rows(booking: Booking, company: Company) -> list[tuple[str, str]]:
    tz = branch_tz(booking.branch, company)
    return [
        ("Código", booking.code),
        ("Servicio", booking.service.name),
        ("Profesional", booking.professional.full_name),
        ("Fecha y hora", format_local(booking.starts_at, tz)),
        ("Duración", f"{booking.service.duration_minutes} min"),
        ("Precio", format_price(booking.price, booking.currency)),
        ("Sucursal", f"{booking.branch.name} — {booking.branch.address or ''}".strip(" —")),
    ]


def booking_ics(booking: Booking, company: Company, *, for_professional: bool) -> str:
    who = booking.client.full_name if for_professional else booking.professional.full_name
    return build_ics(
        uid=f"{booking.id}@ayudio",
        sequence=booking.calendar_sequence,
        summary=f"{booking.service.name} — {who}" if for_professional else f"{booking.service.name} en {company.name}",
        description=f"Código {booking.code}",
        location=f"{booking.branch.name}, {booking.branch.address or ''}".strip(", "),
        starts_at=booking.starts_at,
        ends_at=booking.ends_at,
        cancelled=booking.status.value == "cancelled",
        organizer_name=company.name,
    )


async def notify_booking(
    session: AsyncSession,
    company: Company,
    booking: Booking,
    event: Event,
    *,
    extra_paragraph: str | None = None,
    include_admin: bool = True,
    recipients: tuple[str, ...] = ("client", "professional"),
) -> None:
    """Enqueue emails for the client, the professional and (optionally) the company admin."""
    rows = booking_rows(booking, company)
    policy = (
        f"Puedes cancelar o reprogramar sin costo hasta {company.cancel_min_hours} h antes. "
        f"Cancelaciones posteriores tienen un cargo de {company.late_cancel_fee_pct}%."
    )
    targets: list[tuple[str, str | None]] = []
    if "client" in recipients and event != "unassigned":
        targets.append(("client", booking.client.email))
    if "professional" in recipients:
        targets.append(("professional", booking.professional.email))
    if include_admin and event in ("confirmed", "rescheduled", "cancelled") and company.admin_notification_email:
        targets.append(("admin", company.admin_notification_email))

    for audience, to in targets:
        if not to:
            continue
        title = _TITLES.get((audience, event), "Actualización de reserva")
        paragraphs: list[str] = []
        if extra_paragraph:
            paragraphs.append(extra_paragraph)
        if audience == "client" and event in ("confirmed", "rescheduled", "reminder"):
            paragraphs.append(policy)
        if audience != "client":
            paragraphs.append(
                f"Cliente: {booking.client.full_name or '-'} · {booking.client.phone or booking.client.whatsapp_id or '-'}"
                f" · {booking.client.email or '-'} · canal {booking.channel}"
            )
        attach = audience in ("client", "professional") and event != "unassigned"
        await enqueue(
            session,
            "email.send",
            {
                "to": to,
                "subject": f"{title} · {company.name} · {booking.code}",
                "html": _layout(company, title, rows, paragraphs),
                "text": _text(title, rows, paragraphs),
                "reply_to": company.contact_email,
                "from_name": company.name,
                "ics": booking_ics(booking, company, for_professional=audience == "professional") if attach else None,
                "meta": {"booking_id": str(booking.id), "event": event, "audience": audience},
            },
            company_id=company.id,
        )
