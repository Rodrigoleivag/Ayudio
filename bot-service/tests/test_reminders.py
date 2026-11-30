"""WhatsApp reminder templates: sending, and handling of the quick-reply buttons."""

import json

import httpx
import pytest
import respx
from conftest import slot_time
from test_webhooks import GRAPH, setup, signed, wa_payload  # noqa: F401 - fixture reuse

from bot.channels.base import ChannelContext, InboundMessage
from bot.engine.conversation import ConversationEngine
from bot.state import MemoryStore

CTX = ChannelContext(channel="whatsapp", company_id="c1", company_slug="bella", company_name="Bella", credentials={})


def press(payload):
    return InboundMessage(
        channel="whatsapp",
        message_id=f"r-{payload}",
        user_id="569",
        chat_id="569",
        button_id=payload,
        text="Confirmo asistencia",
    )


@pytest.fixture
async def booked(core):
    b = await core.create_booking(
        "c1",
        {
            "client_id": "cl-1",
            "service_id": "s1",
            "starts_at": slot_time().isoformat(),
            "channel": "whatsapp",
            "idempotency_key": "k",
        },
    )
    return b["code"]


async def test_confirm_button(core, booked):
    engine = ConversationEngine(core, MemoryStore(), None)
    out = await engine.handle(CTX, press(f"rem:confirm:{booked}"))
    assert "Te esperamos" in out[0].text and core.bookings[booked]["client_confirmed_at"]


async def test_cancel_button_still_requires_confirmation(core, booked):
    engine = ConversationEngine(core, MemoryStore(), None)
    out = await engine.handle(CTX, press(f"rem:cancel:{booked}"))
    assert "Cancelar reserva" in out[0].text and [b.title for b in out[0].buttons] == ["✅ Confirmar", "❌ Cancelar"]
    assert core.bookings[booked]["status"] == "confirmed"
    out = await engine.handle(CTX, press(out[0].buttons[0].id))
    assert "quedó cancelada" in out[0].text and core.bookings[booked]["status"] == "cancelled"


async def test_buttons_for_someone_elses_booking(core, booked):
    core.client["id"] = "intruder"
    engine = ConversationEngine(core, MemoryStore(), None)
    assert "No encontré" in (await engine.handle(CTX, press(f"rem:confirm:{booked}")))[0].text
    assert "No encontré" in (await engine.handle(CTX, press(f"rem:cancel:{booked}")))[0].text


async def test_reschedule_button_goes_to_agent_or_human(core, llm, booked):
    llm.add(("tools", [("get_my_bookings", {})]), ("text", "¿Qué día te acomoda?"))
    engine = ConversationEngine(core, MemoryStore(), llm)
    out = await engine.handle(CTX, press(f"rem:reschedule:{booked}"))
    assert out[0].text == "¿Qué día te acomoda?"
    assert booked in llm.calls[0][-1]["content"]

    menu_engine = ConversationEngine(core, MemoryStore(), None)
    out = await menu_engine.handle(CTX, press(f"rem:reschedule:{booked}"))
    assert "equipo" in out[0].text and booked in core.handoff["summary"]


@respx.mock
async def test_send_template_payload_and_errors(setup):  # noqa: F811
    client, runtime, core = setup
    core.channels[("whatsapp", "bella")] = core.channels[("whatsapp", "PN-BELLA")]
    route = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(
        return_value=httpx.Response(200, json={"messages": [{"id": "wamid.T1"}]})
    )
    body = {
        "company_slug": "bella",
        "to": "56911112222",
        "template": "recordatorio_cita",
        "language": "es",
        "body_params": ["María", "Masaje", "lunes 10:00", "Providencia", "ABC12345"],
        "button_payloads": ["rem:confirm:ABC12345", "rem:cancel:ABC12345"],
    }
    assert (await client.post("/internal/send-template", json=body)).status_code == 401
    r = await client.post("/internal/send-template", json=body, headers={"X-Internal-Api-Key": "ik"})
    assert r.status_code == 200 and r.json()["message_id"] == "wamid.T1"
    sent = json.loads(route.calls[0].request.content)
    assert sent["type"] == "template" and sent["template"]["language"] == {"code": "es"}
    comps = sent["template"]["components"]
    assert comps[0] == {"type": "body", "parameters": [{"type": "text", "text": p} for p in body["body_params"]]}
    assert comps[1] == {
        "type": "button",
        "sub_type": "quick_reply",
        "index": "0",
        "parameters": [{"type": "payload", "payload": "rem:confirm:ABC12345"}],
    }
    assert comps[2]["index"] == "1"

    route.mock(return_value=httpx.Response(400, json={"error": {"message": "Template name does not exist"}}))
    r = await client.post("/internal/send-template", json=body, headers={"X-Internal-Api-Key": "ik"})
    assert r.status_code == 502 and "does not exist" in r.json()["detail"]


@respx.mock
async def test_template_button_webhook_roundtrip(setup):  # noqa: F811
    """Meta delivers template quick replies as type=button with the payload we set."""
    client, runtime, core = setup
    code = (
        await core.create_booking(
            "c1",
            {
                "client_id": "cl-1",
                "service_id": "s1",
                "channel": "whatsapp",
                "starts_at": slot_time().isoformat(),
                "idempotency_key": "x",
            },
        )
    )["code"]
    sent = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={}))
    payload = wa_payload(mid="btn-1")
    payload["entry"][0]["changes"][0]["value"]["messages"][0] = {
        "from": "56911112222",
        "id": "btn-1",
        "type": "button",
        "button": {"payload": f"rem:confirm:{code}", "text": "Confirmo asistencia"},
    }
    raw, headers = signed(payload)
    await client.post("/webhooks/whatsapp", content=raw, headers=headers)
    await runtime.drain()
    texts = [
        json.loads(c.request.content)["text"]["body"]
        for c in sent.calls
        if json.loads(c.request.content).get("type") == "text"
    ]
    assert any("Te esperamos" in t for t in texts) and core.bookings[code]["client_confirmed_at"]
