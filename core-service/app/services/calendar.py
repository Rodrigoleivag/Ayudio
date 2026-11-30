"""Google Calendar integration (per company).

* Write: each booking becomes an event in the professional's calendar (tagged with
  extendedProperties.private.ayudio_booking_id).
* Read: busy times of each professional's calendar are imported as availability blocks, so
  appointments added directly in Google are never double-booked by the assistant.

Credentials are per company (encrypted):
  {"type": "oauth", "refresh_token": ..., "client_id": ..., "client_secret": ..., "account_email": ...}
      (created by the "Connect Google Calendar" flow in the admin panel), or
  {"type": "service_account", "info": {...}, "subject": "owner@salon.cl"}   (Google Workspace).
The Google client library is synchronous, so calls run in a worker thread.
"""

import asyncio
from datetime import date, datetime, time, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from ..config import get_settings
from ..logging import get_logger
from ..models import Booking, Company
from ..security import decrypt_secrets
from .availability import branch_tz

log = get_logger(__name__)
SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
]


class CalendarNotConfigured(Exception):
    pass


class CalendarClient(Protocol):
    async def upsert(self, calendar_id: str, event_id: str | None, body: dict) -> str: ...
    async def delete(self, calendar_id: str, event_id: str) -> None: ...
    async def list_calendars(self) -> list[dict]: ...
    async def list_busy(self, calendar_id: str, time_min: datetime, time_max: datetime, tz: ZoneInfo) -> list[dict]: ...


def _credentials(company: Company):
    creds = decrypt_secrets(company.calendar_credentials_encrypted)
    if not creds:
        raise CalendarNotConfigured("company has no calendar credentials")
    if creds.get("type") == "service_account":
        from google.oauth2 import service_account

        c = service_account.Credentials.from_service_account_info(creds["info"], scopes=SCOPES)
        return c.with_subject(creds["subject"]) if creds.get("subject") else c
    if creds.get("type") == "oauth":
        from google.oauth2.credentials import Credentials

        return Credentials(
            None,
            refresh_token=creds["refresh_token"],
            client_id=creds["client_id"],
            client_secret=creds["client_secret"],
            token_uri="https://oauth2.googleapis.com/token",  # noqa: S106 - public endpoint URL
            scopes=SCOPES,
        )
    raise CalendarNotConfigured(f"unknown credential type {creds.get('type')!r}")


def event_body(company: Company, booking: Booking) -> dict[str, Any]:
    tz = str(branch_tz(booking.branch, company))
    client = booking.client
    return {
        "summary": f"{booking.service.name} — {client.full_name or 'Cliente'}",
        "description": "\n".join(
            [
                f"Reserva {booking.code} ({company.name})",
                f"Cliente: {client.full_name or '-'}",
                f"Teléfono: {client.phone or client.whatsapp_id or '-'}",
                f"Email: {client.email or '-'}",
                f"Canal: {booking.channel}",
            ]
        ),
        "location": f"{booking.branch.name}, {booking.branch.address or ''}".strip(", "),
        "start": {"dateTime": booking.starts_at.isoformat(), "timeZone": tz},
        "end": {"dateTime": booking.ends_at.isoformat(), "timeZone": tz},
        "extendedProperties": {"private": {"ayudio_booking_id": str(booking.id), "ayudio_company": company.slug}},
        "reminders": {"useDefault": True},
    }


def busy_from_event(ev: dict, tz: ZoneInfo) -> dict | None:
    """Google event -> busy interval, or None when it must not block availability."""
    if ev.get("status") == "cancelled" or ev.get("transparency") == "transparent":
        return None
    if (ev.get("extendedProperties") or {}).get("private", {}).get("ayudio_booking_id"):
        return None  # created by Ayudio: the booking itself already blocks the slot
    if any(a.get("self") and a.get("responseStatus") == "declined" for a in ev.get("attendees") or []):
        return None
    start, end = ev.get("start") or {}, ev.get("end") or {}
    if "dateTime" in start:
        s = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
        e = datetime.fromisoformat(end["dateTime"].replace("Z", "+00:00"))
        all_day = False
    elif "date" in start:  # all-day (vacation, holiday...): whole local days
        s = datetime.combine(date.fromisoformat(start["date"]), time.min, tzinfo=tz)
        e = datetime.combine(date.fromisoformat(end["date"]), time.min, tzinfo=tz)
        all_day = True
    else:
        return None
    if e <= s:
        return None
    return {"id": ev.get("id"), "starts_at": s, "ends_at": e, "all_day": all_day}


class GoogleCalendar:
    def __init__(self, company: Company | None = None, service=None):
        if service is None:
            from googleapiclient.discovery import build

            service = build("calendar", "v3", credentials=_credentials(company), cache_discovery=False)
        self._svc = service

    async def upsert(self, calendar_id: str, event_id: str | None, body: dict) -> str:
        from googleapiclient.errors import HttpError

        def _run() -> str:
            ev = self._svc.events()
            if event_id:
                try:
                    return ev.update(calendarId=calendar_id, eventId=event_id, body=body, sendUpdates="none").execute()[
                        "id"
                    ]
                except HttpError as e:
                    if e.resp.status not in (404, 410):
                        raise
            return ev.insert(calendarId=calendar_id, body=body, sendUpdates="none").execute()["id"]

        return await asyncio.to_thread(_run)

    async def delete(self, calendar_id: str, event_id: str) -> None:
        from googleapiclient.errors import HttpError

        def _run() -> None:
            try:
                self._svc.events().delete(calendarId=calendar_id, eventId=event_id, sendUpdates="none").execute()
            except HttpError as e:
                if e.resp.status not in (404, 410):
                    raise

        await asyncio.to_thread(_run)

    async def list_calendars(self) -> list[dict]:
        def _run() -> list[dict]:
            out, token = [], None
            while True:
                resp = self._svc.calendarList().list(minAccessRole="writer", pageToken=token).execute()
                out += [
                    {
                        "id": c["id"],
                        "summary": c.get("summaryOverride") or c.get("summary", c["id"]),
                        "primary": bool(c.get("primary")),
                        "access_role": c.get("accessRole"),
                    }
                    for c in resp.get("items", [])
                ]
                token = resp.get("nextPageToken")
                if not token:
                    return out

        return await asyncio.to_thread(_run)

    async def list_busy(self, calendar_id: str, time_min: datetime, time_max: datetime, tz: ZoneInfo) -> list[dict]:
        def _run() -> list[dict]:
            out, token = [], None
            while True:
                resp = (
                    self._svc.events()
                    .list(
                        calendarId=calendar_id,
                        timeMin=time_min.isoformat(),
                        timeMax=time_max.isoformat(),
                        singleEvents=True,  # expands recurring events
                        showDeleted=False,
                        maxResults=2500,
                        pageToken=token,
                    )
                    .execute()
                )
                out += [b for ev in resp.get("items", []) if (b := busy_from_event(ev, tz))]
                token = resp.get("nextPageToken")
                if not token:
                    return out

        return await asyncio.to_thread(_run)


def calendar_for(company: Company) -> CalendarClient | None:
    """A calendar client, or None when sync is disabled for the platform or the company."""
    if get_settings().calendar_backend != "google" or not company.calendar_credentials_encrypted:
        return None
    return GoogleCalendar(company)


def import_window() -> tuple[datetime, datetime]:
    from .timeutil import utcnow

    now = utcnow()
    return now - timedelta(hours=12), now + timedelta(days=get_settings().calendar_import_days)
