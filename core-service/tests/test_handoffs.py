"""Human handoff lifecycle: bot escalates, client keeps writing, staff replies from the admin, closes."""

import json
from datetime import timedelta

import httpx
import respx
from conftest import INTERNAL, identify, jobs
from sqlalchemy import update

from app.db import session_scope
from app.models import Handoff
from app.services.timeutil import utcnow


async def test_handoff_flow(client, tenant):
    cid = tenant["company"]["id"]
    h = tenant["headers"]
    client_id = await identify(client, cid)
    body = {
        "channel": "whatsapp",
        "external_user_id": "56911112222",
        "client_id": client_id,
        "summary": "Reclamo por tinte",
        "transcript": [{"role": "user", "text": "quedó muy oscuro"}],
    }
    r = await client.post(f"/internal/companies/{cid}/handoffs", headers=INTERNAL, json=body)
    assert r.status_code == 201 and r.json()["status"] == "open"
    hid = r.json()["id"]
    # idempotent while open
    assert (await client.post(f"/internal/companies/{cid}/handoffs", headers=INTERNAL, json=body)).json()[
        "status"
    ] == "already_open"
    # the company admin is notified by email
    assert [j.payload["to"] for j in await jobs(kind="email.send")] == ["alerts@acme.example"]

    active = (
        await client.get(
            f"/internal/companies/{cid}/handoffs/active",
            headers=INTERNAL,
            params={"channel": "whatsapp", "external_user_id": "56911112222"},
        )
    ).json()
    assert active == {"active": True, "id": hid}
    r = await client.post(
        f"/internal/companies/{cid}/handoffs/{hid}/messages",
        headers=INTERNAL,
        json={"direction": "in", "text": "¿alguien me puede ayudar?"},
    )
    assert r.status_code == 204

    with respx.mock:
        send = respx.post("http://bot:8000/internal/send").mock(
            return_value=httpx.Response(200, json={"status": "sent"})
        )
        r = await client.post(
            f"/admin/handoffs/{hid}/reply", headers=h, json={"text": "Hola, soy Dani. Te llamo en 5 min."}
        )
    assert r.status_code == 200, r.text
    sent = json.loads(send.calls[0].request.content)
    assert sent == {
        "company_slug": "acme",
        "channel": "whatsapp",
        "chat_id": "56911112222",
        "text": "Hola, soy Dani. Te llamo en 5 min.",
    }
    assert send.calls[0].request.headers["X-Internal-Api-Key"] == "test-internal-key"
    assert [m["role"] for m in r.json()["transcript"]] == ["user", "user", "staff"]

    listed = (await client.get("/admin/handoffs", headers=h)).json()
    assert [x["id"] for x in listed] == [hid]
    await client.post(f"/admin/handoffs/{hid}/close", headers=h)
    active = (
        await client.get(
            f"/internal/companies/{cid}/handoffs/active",
            headers=INTERNAL,
            params={"channel": "whatsapp", "external_user_id": "56911112222"},
        )
    ).json()
    assert active["active"] is False


async def test_forgotten_handoff_expires_and_bot_resumes(client, tenant):
    cid = tenant["company"]["id"]
    await client.post(
        f"/internal/companies/{cid}/handoffs",
        headers=INTERNAL,
        json={"channel": "telegram", "external_user_id": "777", "summary": "duda"},
    )
    async with session_scope() as s:
        await s.execute(update(Handoff).values(updated_at=utcnow() - timedelta(hours=25)))
    active = (
        await client.get(
            f"/internal/companies/{cid}/handoffs/active",
            headers=INTERNAL,
            params={"channel": "telegram", "external_user_id": "777"},
        )
    ).json()
    assert active["active"] is False


async def test_reply_failure_is_reported(client, tenant):
    cid = tenant["company"]["id"]
    hid = (
        await client.post(
            f"/internal/companies/{cid}/handoffs",
            headers=INTERNAL,
            json={"channel": "whatsapp", "external_user_id": "569", "summary": "x"},
        )
    ).json()["id"]
    with respx.mock:
        respx.post("http://bot:8000/internal/send").mock(return_value=httpx.Response(409, json={}))
        r = await client.post(f"/admin/handoffs/{hid}/reply", headers=tenant["headers"], json={"text": "hola"})
    assert r.status_code == 502
