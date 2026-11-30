"""Worker: emails, retries, dedupe, reminders and Google Calendar sync (fake backend)."""

from datetime import timedelta

import pytest
from conftest import INTERNAL, add_service_and_pro, identify, jobs, local_iso, next_weekday
from sqlalchemy import select, update

from app.db import session_scope
from app.jobs import handlers
from app.jobs.queue import enqueue
from app.jobs.worker import run_pending
from app.models import Booking, Job, JobStatus
from app.services.timeutil import utcnow


async def _book(client, tenant, hour=10, day=None, **kw):
    service, pro = await add_service_and_pro(client, tenant, **kw)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": local_iso(day or next_weekday(0), hour),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 201, r.text
    return r.json(), client_id, service, pro


async def test_worker_sends_emails(client, tenant, monkeypatch):
    sent = []

    async def fake_send(payload):
        sent.append(payload)

    monkeypatch.setattr(handlers, "send_email", fake_send)
    await _book(client, tenant)
    await run_pending()
    assert sorted(p["to"] for p in sent) == ["alerts@acme.example", "ana@test.cl", "maria@test.cl"]
    assert all(j.status == JobStatus.DONE for j in await jobs(kind="email.send"))


async def test_failed_job_is_retried_with_backoff_then_marked_failed(monkeypatch):
    async def boom(payload):
        raise ConnectionError("smtp down")

    monkeypatch.setattr(handlers, "send_email", boom)
    async with session_scope() as s:
        await enqueue(s, "email.send", {"to": "x@y.cl"}, max_attempts=2)
    await run_pending()
    [job] = await jobs(kind="email.send")
    assert job.status == JobStatus.QUEUED and job.attempts == 1 and "smtp down" in job.last_error
    async with session_scope() as s:  # fast-forward the backoff
        await s.execute(update(Job).values(run_after=job.created_at))
    await run_pending()
    [job] = await jobs(kind="email.send")
    assert job.status == JobStatus.FAILED and job.attempts == 2


async def test_dedupe_coalesces_queued_jobs():
    async with session_scope() as s:
        for _ in range(3):
            await enqueue(s, "booking.reminders", dedupe_key="booking.reminders")
    assert len(await jobs(kind="booking.reminders")) == 1


async def test_reminder_sent_once(client, tenant, monkeypatch):
    sent = []

    async def fake_send(payload):
        sent.append(payload)

    monkeypatch.setattr(handlers, "send_email", fake_send)
    booking, *_ = await _book(client, tenant)
    await run_pending()
    sent.clear()
    monkeypatch.setattr("app.jobs.handlers.get_settings", lambda: type("S", (), {"reminder_hours_before": 24 * 14})())
    for _ in range(2):
        async with session_scope() as s:
            await enqueue(s, "booking.reminders")
        await run_pending()
    reminders = [p for p in sent if p["meta"]["event"] == "reminder"]
    assert [p["to"] for p in reminders] == ["maria@test.cl"]


class FakeCalendar:
    def __init__(self):
        self.events: dict[tuple[str, str], dict] = {}
        self.n = 0

    async def upsert(self, calendar_id, event_id, body):
        if not event_id or (calendar_id, event_id) not in self.events:
            self.n += 1
            event_id = f"ev{self.n}"
        self.events[(calendar_id, event_id)] = body
        return event_id

    async def delete(self, calendar_id, event_id):
        self.events.pop((calendar_id, event_id), None)


@pytest.fixture
def fake_calendar(monkeypatch):
    cal = FakeCalendar()
    monkeypatch.setattr("app.services.calendar.calendar_for", lambda company: cal)
    return cal


async def test_calendar_sync_create_move_and_cancel(client, tenant, fake_calendar):
    h = tenant["headers"]
    booking, client_id, service, ana = await _book(client, tenant)
    await client.patch(f"/admin/professionals/{ana['id']}", headers=h, json={"google_calendar_id": "ana@cal"})
    await run_pending()
    assert list(fake_calendar.events) == [("ana@cal", "ev1")]
    body = fake_calendar.events[("ana@cal", "ev1")]
    assert body["start"]["timeZone"] == "America/Santiago" and booking["code"] in body["description"]

    # move to another professional: event leaves Ana's calendar and appears in Bea's
    r = await client.post(
        "/admin/professionals",
        headers=h,
        json={
            "branch_id": tenant["branch_id"],
            "full_name": "Bea",
            "email": "bea@test.cl",
            "google_calendar_id": "bea@cal",
            "services": [{"service_id": service["id"]}],
            "schedule": [{"weekday": d, "start": "09:00", "end": "19:00"} for d in range(6)],
        },
    )
    bea = r.json()
    r = await client.post(
        f"/admin/bookings/{booking['id']}/reschedule",
        headers=h,
        json={"starts_at": local_iso(next_weekday(0), 15), "professional_id": bea["id"]},
    )
    assert r.status_code == 200, r.text
    await run_pending()
    assert [k[0] for k in fake_calendar.events] == ["bea@cal"]

    r = await client.post(f"/admin/bookings/{booking['id']}/cancel", headers=h, json={})
    assert r.status_code == 200
    await run_pending()
    assert fake_calendar.events == {}
    async with session_scope() as s:
        b = (await s.execute(select(Booking))).scalar_one()
        assert b.calendar_event_id is None


async def test_autocomplete_past_bookings(client, tenant):
    booking, *_ = await _book(client, tenant)
    async with session_scope() as s:  # move it to two days ago
        b = (await s.execute(select(Booking))).scalar_one()
        shift = (b.starts_at - utcnow()) + timedelta(days=2)
        b.starts_at -= shift
        b.ends_at -= shift
        b.blocked_until -= shift
    async with session_scope() as s:
        await enqueue(s, "booking.autocomplete")
    await run_pending()
    async with session_scope() as s:
        assert (await s.execute(select(Booking.status))).scalar_one().value == "completed"
