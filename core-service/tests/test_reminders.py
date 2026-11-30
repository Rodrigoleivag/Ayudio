"""WhatsApp template reminders (+ email) and attendance confirmation."""

import json
from datetime import timedelta

import httpx
import respx
from conftest import INTERNAL, add_service_and_pro, identify, jobs, local_iso, next_weekday
from sqlalchemy import select, update

from app.db import session_scope
from app.jobs.queue import enqueue
from app.jobs.worker import run_pending
from app.models import Booking
from app.services.timeutil import utcnow

TEMPLATE = {
    "enabled": True,
    "name": "recordatorio_cita",
    "language": "es",
    "hours_before": 24,
    "params": ["client_name", "service", "datetime", "branch", "code"],
    "buttons": ["confirm", "reschedule", "cancel"],
}


async def _setup(client, tenant, template=TEMPLATE):
    r = await client.put(
        "/admin/channels/whatsapp",
        headers=tenant["headers"],
        json={
            "enabled": True,
            "external_id": "PN1",
            "credentials": {"access_token": "t"},
            "settings": {"reminder_template": template},
        },
    )
    assert r.status_code == 200, r.text
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    b = (
        await client.post(
            f"/internal/companies/{cid}/bookings",
            headers=INTERNAL,
            json={
                "client_id": client_id,
                "service_id": service["id"],
                "starts_at": local_iso(next_weekday(0), 10),
                "channel": "whatsapp",
            },
        )
    ).json()
    await run_pending()
    return b, client_id


async def _move_booking_to(hours_from_now: float):
    async with session_scope() as s:
        b = (await s.execute(select(Booking))).scalar_one()
        shift = b.starts_at - (utcnow() + timedelta(hours=hours_from_now))
        await s.execute(
            update(Booking).values(
                starts_at=Booking.starts_at - shift,
                ends_at=Booking.ends_at - shift,
                blocked_until=Booking.blocked_until - shift,
            )
        )


async def _run_reminders():
    async with session_scope() as s:
        await enqueue(s, "booking.reminders")


async def test_template_settings_are_validated(client, tenant):
    h = tenant["headers"]
    bad = {**TEMPLATE, "name": "Recordatorio Cita!"}
    r = await client.put("/admin/channels/whatsapp", headers=h, json={"settings": {"reminder_template": bad}})
    assert r.status_code == 422
    r = await client.put(
        "/admin/channels/whatsapp",
        headers=h,
        json={"settings": {"reminder_template": {**TEMPLATE, "buttons": ["party"]}}},
    )
    assert r.status_code == 422
    r = await client.put("/admin/channels/telegram", headers=h, json={"settings": {"reminder_template": TEMPLATE}})
    assert r.status_code == 422
    ok = await client.put("/admin/channels/whatsapp", headers=h, json={"settings": {"reminder_template": TEMPLATE}})
    assert ok.status_code == 200, ok.text
    assert ok.json()["settings"]["reminder_template"]["name"] == "recordatorio_cita"


async def test_whatsapp_and_email_reminder(client, tenant):
    booking, _ = await _setup(client, tenant)
    await _move_booking_to(30)  # outside the 24 h window -> nothing yet
    await _run_reminders()
    await run_pending()
    assert not await jobs(kind="whatsapp.reminder")

    await _move_booking_to(20)
    await _run_reminders()
    with respx.mock:
        route = respx.post("http://bot:8000/internal/send-template").mock(
            return_value=httpx.Response(200, json={"status": "sent"})
        )
        await run_pending()
    sent = json.loads(route.calls[0].request.content)
    assert sent["company_slug"] == "acme" and sent["to"] == "56911112222" and sent["template"] == "recordatorio_cita"
    assert sent["body_params"][0] == "María" and sent["body_params"][4] == booking["code"]
    assert sent["button_payloads"] == [
        f"rem:confirm:{booking['code']}",
        f"rem:reschedule:{booking['code']}",
        f"rem:cancel:{booking['code']}",
    ]
    reminder_emails = [j for j in await jobs(kind="email.send") if j.payload["meta"]["event"] == "reminder"]
    assert [j.payload["to"] for j in reminder_emails] == ["maria@test.cl"]

    # only once
    await _run_reminders()
    await run_pending()
    assert len(await jobs(kind="whatsapp.reminder")) == 1


async def test_failed_send_is_retried(client, tenant):
    await _setup(client, tenant)
    await _move_booking_to(20)
    await _run_reminders()
    with respx.mock:
        respx.post("http://bot:8000/internal/send-template").mock(return_value=httpx.Response(502, json={}))
        await run_pending()
    [job] = await jobs(kind="whatsapp.reminder")
    assert job.status.value == "queued" and job.attempts == 1 and "502" in job.last_error


async def test_disabled_template_sends_email_only(client, tenant):
    await _setup(client, tenant, template={**TEMPLATE, "enabled": False})
    await _move_booking_to(20)
    await _run_reminders()
    await run_pending()
    assert not await jobs(kind="whatsapp.reminder")
    assert any(j.payload["meta"]["event"] == "reminder" for j in await jobs(kind="email.send"))


async def test_confirm_attendance(client, tenant):
    booking, client_id = await _setup(client, tenant)
    cid = tenant["company"]["id"]
    other = await identify(client, cid, external_id="56900000009", email="o@t.cl")
    r = await client.post(
        f"/internal/companies/{cid}/bookings/{booking['code']}/confirm-attendance",
        headers=INTERNAL,
        json={"client_id": other},
    )
    assert r.status_code == 404
    r = await client.post(
        f"/internal/companies/{cid}/bookings/{booking['code']}/confirm-attendance",
        headers=INTERNAL,
        json={"client_id": client_id},
    )
    assert r.status_code == 200 and r.json()["client_confirmed_at"]
    admin_view = (await client.get(f"/admin/bookings/{booking['id']}", headers=tenant["headers"])).json()
    assert admin_view["client_confirmed_at"]


async def test_send_test_reminder(client, tenant):
    h = tenant["headers"]
    r = await client.post("/admin/channels/whatsapp/test-reminder", headers=h, json={"to": "+56 9 1234 5678"})
    assert r.status_code == 422  # not configured yet
    await client.put(
        "/admin/channels/whatsapp",
        headers=h,
        json={
            "enabled": True,
            "external_id": "PN1",
            "credentials": {"access_token": "t"},
            "settings": {"reminder_template": TEMPLATE},
        },
    )
    with respx.mock:
        route = respx.post("http://bot:8000/internal/send-template").mock(
            return_value=httpx.Response(200, json={"status": "sent"})
        )
        r = await client.post("/admin/channels/whatsapp/test-reminder", headers=h, json={"to": "+56 9 1234 5678"})
    assert r.status_code == 200
    assert json.loads(route.calls[0].request.content)["to"] == "56912345678"
    with respx.mock:
        respx.post("http://bot:8000/internal/send-template").mock(
            return_value=httpx.Response(502, text='{"error":{"message":"template name does not exist"}}')
        )
        r = await client.post("/admin/channels/whatsapp/test-reminder", headers=h, json={"to": "56912345678"})
    assert r.status_code == 502 and "does not exist" in r.json()["detail"]
