import hashlib
import hmac
import json
import re
from datetime import date, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

from app.db import session_scope
from app.jobs.worker import run_pending
from app.main import app as core_app
from app.models import Booking, Client, Job
from bot.core_client import CoreClient
from bot.engine.llm import LLMReply, ToolCall
from bot.main import Runtime, create_app
from bot.state import MemoryStore

GRAPH = "https://graph.facebook.com/v21.0"
pytestmark = pytest.mark.asyncio(loop_scope="session")


def next_monday() -> date:
    today = date.today()
    return today + timedelta(days=(0 - today.weekday()) % 7 + 7)


def _last_tool(messages, name_hint):
    for m in reversed(messages):
        if m["role"] == "tool" and name_hint in m["content"]:
            return json.loads(m["content"])
    raise AssertionError(f"no tool result containing {name_hint}")


class DataDrivenLLM:
    """Behaves like a tool-using model, choosing arguments from REAL tool results returned by core-service."""

    def __init__(self):
        self.step = 0
        self.messages_seen = []

    async def complete(self, messages, tools):
        self.messages_seen.append(messages)
        last = messages[-1]

        def call(name, **a):
            return LLMReply(None, [ToolCall(f"c{self.step}", name, json.dumps(a))])

        self.step += 1
        user = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        if last["role"] == "user" and "masaje" in user.lower():
            return call("list_services", category="Masajes")
        if last["role"] == "tool" and '"services"' in last["content"]:
            svc = next(s for s in json.loads(last["content"])["services"] if s["name"] == "Masaje Relajante 60 min")
            return call(
                "check_availability",
                service_id=svc["service_id"],
                date=next_monday().isoformat(),
                time_from="09:00",
                time_to="12:00",
            )
        if last["role"] == "tool" and '"slots"' in last["content"]:
            slots = json.loads(last["content"])["slots"]
            return LLMReply("Tengo: " + ", ".join(f"{s['label']} con {s['professional_name']}" for s in slots[:3]))
        if last["role"] == "user" and "@" in user:
            return call(
                "update_my_profile",
                full_name="María Pérez",
                email="maria.perez@example.com",
            )
        if last["role"] == "tool" and '"saved"' in last["content"]:
            svc = next(
                s for s in _last_tool(messages, '"services"')["services"] if s["name"] == "Masaje Relajante 60 min"
            )
            slot = _last_tool(messages, '"slots"')["slots"][0]
            return call(
                "propose_booking",
                service_id=svc["service_id"],
                starts_at=slot["starts_at"],
                professional_id=slot["professional_id"],
            )
        if last["role"] == "tool" and "awaiting_user_confirmation" in last["content"]:
            return LLMReply("¡Perfecto! Revisa el resumen y confirma 👇")
        return LLMReply("¿En qué más te ayudo?")


def wa_message(mid, text=None, button_id=None):
    m = {"from": "56987654321", "id": mid, "timestamp": "1"}
    if button_id:
        m.update(
            type="interactive",
            interactive={
                "type": "button_reply",
                "button_reply": {"id": button_id, "title": "ok"},
            },
        )
    else:
        m.update(type="text", text={"body": text})
    body = {
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "PN-BELLA"},
                            "contacts": [{"profile": {"name": "María"}, "wa_id": "56987654321"}],
                            "messages": [m],
                        },
                    }
                ]
            }
        ]
    }
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(b"e2e-app-secret", raw, hashlib.sha256).hexdigest()
    return raw, {"X-Hub-Signature-256": sig, "Content-Type": "application/json"}


@respx.mock
async def test_customer_books_over_whatsapp_end_to_end():
    respx.route(host="core").pass_through()
    core_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=core_app), base_url="http://core")
    # Company admin connects WhatsApp from the admin panel API
    token = (
        await core_http.post(
            "/auth/login",
            json={"email": "admin@bella.example", "password": "seed-password-123"},
        )
    ).json()["access_token"]
    r = await core_http.put(
        "/admin/channels/whatsapp",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "enabled": True,
            "external_id": "PN-BELLA",
            "public_handle": "+56912345678",
            "credentials": {"access_token": "bella-token"},
        },
    )
    assert r.status_code == 200, r.text

    llm = DataDrivenLLM()
    runtime = Runtime(
        core=CoreClient(
            base_url="http://core",
            api_key="e2e-key",
            transport=httpx.ASGITransport(app=core_app),
        ),
        store=MemoryStore(),
        llm=llm,
        http=httpx.AsyncClient(),
    )
    bot = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(runtime)), base_url="http://bot")
    sent = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={}))

    async def say(mid, text=None, button_id=None):
        raw, headers = wa_message(mid, text, button_id)
        assert (await bot.post("/webhooks/whatsapp", content=raw, headers=headers)).status_code == 200
        await runtime.drain()
        replies = [json.loads(c.request.content) for c in sent.calls if "status" not in json.loads(c.request.content)]
        sent.calls.reset()
        return replies

    replies = await say("m1", "Hola, quiero un masaje relajante el lunes en la mañana")
    options = replies[-1]["text"]["body"]
    assert options.startswith("Tengo:") and "Carla Muñoz" in options and "lunes" in options

    replies = await say("m2", "Me llamo María Pérez, maria.perez@example.com. La primera opción")
    inter = replies[-1]["interactive"]
    summary = inter["body"]["text"]
    assert "Masaje Relajante 60 min" in summary and "$35.000" in summary and "Providencia" in summary
    confirm_id = inter["action"]["buttons"][0]["reply"]["id"]

    async with session_scope() as s:
        assert (await s.execute(select(Booking))).first() is None  # nothing booked before confirmation

    replies = await say("m3", button_id=confirm_id)
    confirmation = replies[-1]["text"]["body"]
    code = re.search(r"Código \*([A-Z0-9]{8})\*", confirmation).group(1)

    async with session_scope() as s:
        booking = (await s.execute(select(Booking))).scalar_one()
        client = await s.get(Client, booking.client_id)
        assert booking.code == code and booking.status.value == "confirmed" and booking.channel == "whatsapp"
        assert booking.price == 35000 and booking.professional.full_name == "Carla Muñoz"
        assert client.whatsapp_id == "56987654321" and client.email == "maria.perez@example.com"
        emails = [j.payload["to"] for j in (await s.execute(select(Job).where(Job.kind == "email.send"))).scalars()]
    assert sorted(emails) == [
        "admin@bella.example",
        "carla@bella.example",
        "maria.perez@example.com",
    ]

    # pressing confirm again (double tap / re-delivery with another id) does not create a second booking
    await say("m4", button_id=confirm_id)
    async with session_scope() as s:
        assert len((await s.execute(select(Booking))).all()) == 1

    processed = await run_pending()
    assert processed >= 3
    await bot.aclose()
    await core_http.aclose()
