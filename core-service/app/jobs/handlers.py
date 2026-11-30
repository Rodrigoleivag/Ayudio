"""Job handlers. Each handler receives (session, job_payload, company_id) and must be idempotent."""

import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..jobs.queue import enqueue
from ..logging import get_logger
from ..models import (
    Booking,
    BookingStatus,
    Branch,
    Channel,
    ChannelConfig,
    Company,
    ExceptionKind,
    Professional,
    ScheduleException,
)
from ..services import calendar as calendar_mod
from ..services import messaging
from ..services.availability import branch_tz
from ..services.email_sender import send_email
from ..services.notifications import notify_booking
from ..services.timeutil import utcnow

log = get_logger(__name__)
Handler = Callable[[AsyncSession, dict, uuid.UUID | None], Awaitable[None]]
HANDLERS: dict[str, Handler] = {}


def handler(kind: str):
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return deco


@handler("email.send")
async def _email(session: AsyncSession, payload: dict, company_id) -> None:
    await send_email(payload)


@handler("calendar.upsert")
async def _calendar_upsert(session: AsyncSession, payload: dict, company_id) -> None:
    booking = await session.get(Booking, uuid.UUID(payload["booking_id"]))
    if not booking or booking.status != BookingStatus.CONFIRMED:
        return
    company = await session.get(Company, booking.company_id)
    prof = booking.professional
    cal = calendar_mod.calendar_for(company)
    if cal is None or not prof.google_calendar_id:
        log.info("calendar_sync_skipped", booking=booking.code, reason="not configured")
        return
    event_id = await cal.upsert(
        prof.google_calendar_id, booking.calendar_event_id, calendar_mod.event_body(company, booking)
    )
    booking.calendar_event_id = event_id


@handler("calendar.delete")
async def _calendar_delete(session: AsyncSession, payload: dict, company_id) -> None:
    booking = await session.get(Booking, uuid.UUID(payload["booking_id"]))
    if not booking:
        return
    event_id = payload.get("event_id")
    prof_id = uuid.UUID(payload["professional_id"])
    if not event_id and prof_id == booking.professional_id and booking.status == BookingStatus.CANCELLED:
        event_id = booking.calendar_event_id
    if not event_id:
        return
    company = await session.get(Company, booking.company_id)
    prof = await session.get(Professional, prof_id)
    cal = calendar_mod.calendar_for(company)
    if cal is None or not prof or not prof.google_calendar_id:
        return
    await cal.delete(prof.google_calendar_id, event_id)
    if booking.calendar_event_id == event_id:
        booking.calendar_event_id = None


async def _whatsapp_config(session: AsyncSession, company_id) -> ChannelConfig | None:
    stmt = select(ChannelConfig).where(
        ChannelConfig.company_id == company_id, ChannelConfig.channel == Channel.WHATSAPP
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _reminder_template(cfg: ChannelConfig | None) -> dict | None:
    if not cfg or not cfg.enabled:
        return None
    tpl = (cfg.settings or {}).get("reminder_template") or {}
    return tpl if tpl.get("enabled") and tpl.get("name") else None


@handler("calendar.pull_all")
async def _calendar_pull_all(session: AsyncSession, payload: dict, company_id) -> None:
    """Periodic fan-out: one import job per company with Google Calendar connected."""
    if get_settings().calendar_backend != "google":
        return
    ids = (
        await session.execute(
            select(Company.id).where(Company.active.is_(True), Company.calendar_credentials_encrypted.is_not(None))
        )
    ).scalars()
    for cid in ids:
        await enqueue(
            session,
            "calendar.pull_busy",
            {"company_id": str(cid)},
            company_id=cid,
            dedupe_key=f"calendar.pull_busy:{cid}",
        )


@handler("calendar.pull_busy")
async def _calendar_pull_busy(session: AsyncSession, payload: dict, company_id) -> None:
    """Import busy times of every professional's Google Calendar as availability blocks."""
    company = await session.get(Company, uuid.UUID(payload["company_id"]))
    if company is None:
        return
    cal = calendar_mod.calendar_for(company)
    if cal is None:
        return
    pros = (
        (
            await session.execute(
                select(Professional).where(
                    Professional.company_id == company.id,
                    Professional.active.is_(True),
                    Professional.google_calendar_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    own_event_ids = set(
        (
            await session.execute(
                select(Booking.calendar_event_id).where(
                    Booking.company_id == company.id, Booking.calendar_event_id.is_not(None)
                )
            )
        ).scalars()
    )
    time_min, time_max = calendar_mod.import_window()
    for prof in pros:
        tz = branch_tz(await session.get(Branch, prof.branch_id), company)
        try:
            busy = await cal.list_busy(prof.google_calendar_id, time_min, time_max, tz)
        except Exception as exc:  # noqa: BLE001 - keep previous blocks; report on the professional
            prof.calendar_sync_error = f"{type(exc).__name__}: {exc}"[:1000]
            log.warning("calendar_import_failed", professional=str(prof.id), error=str(exc))
            continue
        await session.execute(
            delete(ScheduleException).where(
                ScheduleException.professional_id == prof.id, ScheduleException.source == "google"
            )
        )
        for b in busy:
            if b["id"] in own_event_ids:
                continue
            session.add(
                ScheduleException(
                    company_id=company.id,
                    branch_id=prof.branch_id,
                    professional_id=prof.id,
                    kind=ExceptionKind.BLOCK,
                    starts_at=b["starts_at"],
                    ends_at=b["ends_at"],
                    source="google",
                    external_ref=b["id"],
                    reason="Ocupado en Google Calendar" + (" (todo el día)" if b["all_day"] else ""),
                )
            )
        prof.calendar_synced_at, prof.calendar_sync_error = utcnow(), None
    await session.flush()
    log.info("calendar_imported", company=company.slug, professionals=len(pros))


@handler("booking.reminders")
async def _reminders(session: AsyncSession, payload: dict, company_id) -> None:
    """Email + WhatsApp template reminders. Timing: the company's WhatsApp template `hours_before`
    (if configured) or REMINDER_HOURS_BEFORE."""
    now = utcnow()
    rows = (
        (
            await session.execute(
                select(Booking)
                .where(
                    Booking.status == BookingStatus.CONFIRMED,
                    Booking.reminder_sent_at.is_(None),
                    Booking.starts_at > now + timedelta(hours=1),
                    Booking.starts_at <= now + timedelta(hours=max(72, get_settings().reminder_hours_before)),
                )
                .with_for_update(skip_locked=True)
                .limit(500)
            )
        )
        .scalars()
        .all()
    )
    companies: dict = {}
    sent = 0
    for booking in rows:
        if booking.company_id not in companies:
            company = await session.get(Company, booking.company_id)
            wa = await _whatsapp_config(session, company.id)
            tpl = _reminder_template(wa)
            hours = tpl.get("hours_before", 24) if tpl else get_settings().reminder_hours_before
            companies[booking.company_id] = (company, tpl, hours)
        company, tpl, hours = companies[booking.company_id]
        if booking.starts_at > now + timedelta(hours=hours):
            continue
        await notify_booking(session, company, booking, "reminder", include_admin=False, recipients=("client",))
        if tpl and booking.client.whatsapp_id:
            await enqueue(session, "whatsapp.reminder", {"booking_id": str(booking.id)}, company_id=company.id)
        booking.reminder_sent_at = now
        sent += 1
    if sent:
        log.info("reminders_enqueued", count=sent)


@handler("whatsapp.reminder")
async def _whatsapp_reminder(session: AsyncSession, payload: dict, company_id) -> None:
    booking = await session.get(Booking, uuid.UUID(payload["booking_id"]))
    if not booking or booking.status != BookingStatus.CONFIRMED or booking.starts_at <= utcnow():
        return
    company = await session.get(Company, booking.company_id)
    wa = await _whatsapp_config(session, company.id)
    tpl = _reminder_template(wa)
    if not tpl or not booking.client.whatsapp_id:
        return
    await messaging.bot_post(
        "/internal/send-template",
        messaging.template_payload(
            company, booking.client.whatsapp_id, tpl, messaging.reminder_param_values(booking, company), booking.code
        ),
    )


@handler("booking.autocomplete")
async def _autocomplete(session: AsyncSession, payload: dict, company_id) -> None:
    """Past confirmed bookings become 'completed' (admins can still flip them to 'no_show')."""
    res = await session.execute(
        update(Booking)
        .where(Booking.status == BookingStatus.CONFIRMED, Booking.ends_at < utcnow() - timedelta(hours=12))
        .values(status=BookingStatus.COMPLETED)
    )
    if res.rowcount:
        log.info("bookings_autocompleted", count=res.rowcount)
