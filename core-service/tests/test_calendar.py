"""Google Calendar: OAuth connection, client contract, busy-time import into availability."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from conftest import INTERNAL, add_service_and_pro, identify, local_iso, next_weekday, onboard_company
from googleapiclient.discovery import build
from googleapiclient.http import HttpMockSequence
from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.jobs.queue import enqueue
from app.jobs.worker import run_pending
from app.models import Company, ScheduleException
from app.security import decrypt_secrets, encrypt_secrets
from app.services import calendar as cal

SCL = ZoneInfo("America/Santiago")


# ------------------------------------------------------------------ event filtering
def test_busy_from_event_rules():
    timed = {
        "id": "e1",
        "start": {"dateTime": "2026-12-07T10:00:00-03:00"},
        "end": {"dateTime": "2026-12-07T11:00:00-03:00"},
    }
    b = cal.busy_from_event(timed, SCL)
    assert b["starts_at"] == datetime(2026, 12, 7, 13, 0, tzinfo=UTC) and not b["all_day"]
    assert cal.busy_from_event({**timed, "status": "cancelled"}, SCL) is None
    assert cal.busy_from_event({**timed, "transparency": "transparent"}, SCL) is None
    ours = {**timed, "extendedProperties": {"private": {"ayudio_booking_id": "x"}}}
    assert cal.busy_from_event(ours, SCL) is None
    declined = {**timed, "attendees": [{"self": True, "responseStatus": "declined"}]}
    assert cal.busy_from_event(declined, SCL) is None
    allday = cal.busy_from_event({"id": "v", "start": {"date": "2026-12-24"}, "end": {"date": "2026-12-26"}}, SCL)
    assert allday["starts_at"] == datetime(2026, 12, 24, tzinfo=SCL) and allday["ends_at"] == datetime(
        2026, 12, 26, tzinfo=SCL
    )
    assert allday["all_day"]


# ------------------------------------------------------------------ real google client, mocked HTTP
class RecordingHttp(HttpMockSequence):
    def __init__(self, responses):
        super().__init__(responses)
        self.requests = []

    def request(self, uri, method="GET", body=None, headers=None, *a, **kw):
        self.requests.append((method, uri))
        return super().request(uri, method, body, headers, *a, **kw)


async def test_google_client_lists_busy_with_pagination_and_calendars():
    page1 = {
        "items": [
            {"id": "a", "start": {"dateTime": "2026-12-07T10:00:00Z"}, "end": {"dateTime": "2026-12-07T11:00:00Z"}},
            {
                "id": "b",
                "transparency": "transparent",
                "start": {"dateTime": "2026-12-07T12:00:00Z"},
                "end": {"dateTime": "2026-12-07T13:00:00Z"},
            },
        ],
        "nextPageToken": "P2",
    }
    page2 = {"items": [{"id": "c", "start": {"date": "2026-12-08"}, "end": {"date": "2026-12-09"}}]}
    cals = {"items": [{"id": "ana@salon.cl", "summary": "Ana", "accessRole": "owner", "primary": True}]}
    http = RecordingHttp([({"status": "200"}, json.dumps(p)) for p in (page1, page2, cals)])
    client = cal.GoogleCalendar(service=build("calendar", "v3", http=http, static_discovery=True))
    busy = await client.list_busy(
        "ana@salon.cl", datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC), SCL
    )
    assert [b["id"] for b in busy] == ["a", "c"]
    q = parse_qs(urlparse(http.requests[0][1]).query)
    assert q["singleEvents"] == ["true"] and q["showDeleted"] == ["false"] and "timeMin" in q
    assert "ana%40salon.cl/events" in http.requests[0][1]
    assert parse_qs(urlparse(http.requests[1][1]).query)["pageToken"] == ["P2"]
    assert await client.list_calendars() == [
        {"id": "ana@salon.cl", "summary": "Ana", "primary": True, "access_role": "owner"}
    ]
    assert parse_qs(urlparse(http.requests[2][1]).query)["minAccessRole"] == ["writer"]


# ------------------------------------------------------------------ import job
class FakeGoogle:
    def __init__(self):
        self.busy: dict[str, list] = {}
        self.fail: set[str] = set()
        self.events: dict = {}

    async def list_busy(self, calendar_id, time_min, time_max, tz):
        if calendar_id in self.fail:
            raise RuntimeError("invalid_grant: token revoked")
        return self.busy.get(calendar_id, [])

    async def upsert(self, calendar_id, event_id, body):
        eid = event_id or f"ours-{len(self.events) + 1}"
        self.events[eid] = body
        return eid

    async def delete(self, calendar_id, event_id):
        self.events.pop(event_id, None)

    async def list_calendars(self):
        return [{"id": "ana@cal", "summary": "Ana", "primary": False, "access_role": "writer"}]


@pytest.fixture
def google(monkeypatch):
    fake = FakeGoogle()
    monkeypatch.setattr(get_settings(), "calendar_backend", "google")
    monkeypatch.setattr(cal, "calendar_for", lambda company: fake if company.calendar_credentials_encrypted else None)
    return fake


async def _connect(tenant):
    async with session_scope() as s:
        c = await s.get(Company, tenant["company"]["id"])
        c.calendar_credentials_encrypted = encrypt_secrets(
            {
                "type": "oauth",
                "refresh_token": "r",
                "client_id": "i",
                "client_secret": "s",
                "account_email": "owner@gmail.com",
            }
        )


async def test_imported_busy_time_blocks_availability(client, tenant, google):
    service, pro = await add_service_and_pro(client, tenant)
    await _connect(tenant)
    monday = next_weekday(0)
    slot = datetime.fromisoformat(local_iso(monday, 15))
    google.busy["ana@cal"] = [
        {"id": "dentist", "starts_at": slot, "ends_at": slot + timedelta(hours=1), "all_day": False}
    ]
    r = await client.patch(
        f"/admin/professionals/{pro['id']}", headers=tenant["headers"], json={"google_calendar_id": "ana@cal"}
    )
    assert r.status_code == 200
    await run_pending()  # calendar.pull_busy enqueued by the calendar assignment

    cid = tenant["company"]["id"]
    slots = (
        await client.get(
            f"/internal/companies/{cid}/availability",
            headers=INTERNAL,
            params={"service_id": service["id"], "date_from": monday.isoformat(), "limit": 60},
        )
    ).json()["slots"]
    times = [s["local_time"] for s in slots]
    assert "15:00" not in times and "14:30" not in times and "16:00" in times
    client_id = await identify(client, cid)
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": slot.isoformat(),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 409

    ex = (await client.get("/admin/exceptions", headers=tenant["headers"])).json()
    assert [(e["source"], e["reason"]) for e in ex] == [("google", "Ocupado en Google Calendar")]
    assert (await client.delete(f"/admin/exceptions/{ex[0]['id']}", headers=tenant["headers"])).status_code == 409

    status = (await client.get("/admin/calendar/status", headers=tenant["headers"])).json()
    assert status["connected"] and status["account_email"] == "owner@gmail.com"
    assert status["professionals"][0]["synced_at"] and status["professionals"][0]["sync_error"] is None


async def test_resync_replaces_and_errors_keep_previous_blocks(client, tenant, google):
    _, pro = await add_service_and_pro(client, tenant)
    await _connect(tenant)
    await client.patch(
        f"/admin/professionals/{pro['id']}", headers=tenant["headers"], json={"google_calendar_id": "ana@cal"}
    )
    t = datetime.fromisoformat(local_iso(next_weekday(1), 10))
    google.busy["ana@cal"] = [{"id": "x", "starts_at": t, "ends_at": t + timedelta(hours=1), "all_day": False}]
    await run_pending()
    google.busy["ana@cal"] = [
        {"id": "y", "starts_at": t + timedelta(hours=3), "ends_at": t + timedelta(hours=4), "all_day": False}
    ]
    await client.post("/admin/calendar/sync", headers=tenant["headers"])
    await run_pending()
    async with session_scope() as s:
        assert [e.external_ref for e in (await s.execute(select(ScheduleException))).scalars()] == ["y"]

    google.fail.add("ana@cal")
    await client.post("/admin/calendar/sync", headers=tenant["headers"])
    await run_pending()
    async with session_scope() as s:
        assert [e.external_ref for e in (await s.execute(select(ScheduleException))).scalars()] == ["y"]
    status = (await client.get("/admin/calendar/status", headers=tenant["headers"])).json()
    assert "token revoked" in status["professionals"][0]["sync_error"]


async def test_own_booking_events_are_not_imported(client, tenant, google):
    service, pro = await add_service_and_pro(client, tenant)
    await _connect(tenant)
    await client.patch(
        f"/admin/professionals/{pro['id']}", headers=tenant["headers"], json={"google_calendar_id": "ana@cal"}
    )
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    start = datetime.fromisoformat(local_iso(next_weekday(2), 11))
    await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": start.isoformat(),
            "channel": "whatsapp",
        },
    )
    await run_pending()  # writes our event into the fake calendar
    [eid] = list(google.events)
    # Google returns our own event back (e.g. extendedProperties stripped by a copy): it must not become a block
    google.busy["ana@cal"] = [{"id": eid, "starts_at": start, "ends_at": start + timedelta(hours=1), "all_day": False}]
    async with session_scope() as s:
        await enqueue(s, "calendar.pull_busy", {"company_id": cid})
    await run_pending()
    async with session_scope() as s:
        assert (await s.execute(select(ScheduleException))).first() is None


async def test_periodic_fanout_only_connected_companies(client, root, tenant, google):
    other = await onboard_company(client, root, "otra")
    await _connect(tenant)
    async with session_scope() as s:
        await enqueue(s, "calendar.pull_all")
    await run_pending()
    from conftest import jobs

    assert [j.payload["company_id"] for j in await jobs(kind="calendar.pull_busy")] == [tenant["company"]["id"]]
    assert other  # second company had no credentials


async def test_disconnect_removes_credentials_and_imported_blocks(client, tenant, google):
    _, pro = await add_service_and_pro(client, tenant)
    await _connect(tenant)
    await client.patch(
        f"/admin/professionals/{pro['id']}", headers=tenant["headers"], json={"google_calendar_id": "ana@cal"}
    )
    t = datetime.fromisoformat(local_iso(next_weekday(1), 10))
    google.busy["ana@cal"] = [{"id": "x", "starts_at": t, "ends_at": t + timedelta(hours=1), "all_day": False}]
    await run_pending()
    assert (await client.delete("/admin/calendar", headers=tenant["headers"])).status_code == 204
    assert (await client.get("/admin/calendar/status", headers=tenant["headers"])).json()["connected"] is False
    assert (await client.get("/admin/exceptions", headers=tenant["headers"])).json() == []


# ------------------------------------------------------------------ OAuth connection flow
@pytest.fixture
def oauth(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "google_oauth_client_id", "cid.apps.googleusercontent.com")
    monkeypatch.setattr(s, "google_oauth_client_secret", "csecret")
    monkeypatch.setattr(s, "google_oauth_redirect_uri", "https://api.example.com/calendar/oauth/callback")
    monkeypatch.setattr(s, "admin_panel_url", "https://admin.example.com")


async def test_oauth_not_configured(client, tenant):
    assert (await client.get("/admin/calendar/oauth/start", headers=tenant["headers"])).status_code == 409


async def test_oauth_connect_flow(client, tenant, oauth):
    r = await client.get("/admin/calendar/oauth/start", headers=tenant["headers"])
    url = urlparse(r.json()["authorization_url"])
    q = parse_qs(url.query)
    assert url.netloc == "accounts.google.com" and q["access_type"] == ["offline"] and q["prompt"] == ["consent"]
    assert "https://www.googleapis.com/auth/calendar.events" in q["scope"][0]
    state = q["state"][0]

    with respx.mock:
        token = respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "ya29.x",
                    "refresh_token": "1//refresh",
                    "scope": "openid email",
                    "expires_in": 3600,
                },
            )
        )
        respx.get("https://openidconnect.googleapis.com/v1/userinfo").mock(
            return_value=httpx.Response(200, json={"email": "duena@gmail.com"})
        )
        r = await client.get("/calendar/oauth/callback", params={"state": state, "code": "4/abc"})
    assert r.status_code == 302
    assert r.headers["location"] == "https://admin.example.com/settings/calendar?calendar=connected"
    sent = parse_qs(token.calls[0].request.content.decode())
    assert sent["code"] == ["4/abc"] and sent["grant_type"] == ["authorization_code"]
    async with session_scope() as s:
        c = await s.get(Company, tenant["company"]["id"])
        creds = decrypt_secrets(c.calendar_credentials_encrypted)
    assert creds["refresh_token"] == "1//refresh" and creds["account_email"] == "duena@gmail.com"
    assert "1//refresh" not in (c.calendar_credentials_encrypted or "")


async def test_oauth_callback_rejections(client, root, tenant, oauth):
    r = await client.get("/calendar/oauth/callback", params={"state": "forged", "code": "x"})
    assert "invalid_state" in r.headers["location"]
    state = parse_qs(
        urlparse(
            (await client.get("/admin/calendar/oauth/start", headers=tenant["headers"])).json()["authorization_url"]
        ).query
    )["state"][0]
    r = await client.get("/calendar/oauth/callback", params={"state": state, "error": "access_denied"})
    assert "reason=access_denied" in r.headers["location"]
    with respx.mock:
        respx.post("https://oauth2.googleapis.com/token").mock(
            return_value=httpx.Response(200, json={"access_token": "a"})
        )  # no refresh token
        r = await client.get("/calendar/oauth/callback", params={"state": state, "code": "x"})
    assert "no_refresh_token" in r.headers["location"]
    # the user who started the flow was deactivated meanwhile -> refused
    from app.models import User

    async with session_scope() as sess:
        u = (await sess.execute(select(User).where(User.email == "owner@acme.example"))).scalar_one()
        u.active = False
    r = await client.get("/calendar/oauth/callback", params={"state": state, "code": "x"})
    assert "reason=forbidden" in r.headers["location"]
