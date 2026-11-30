"""HTTP layer: signature verification, tenant routing, dedup, enable/disable, outbound payloads."""

import hashlib
import hmac
import json

import httpx
import pytest
import respx
from conftest import FakeCore

from bot.channels import telegram as tg
from bot.channels import whatsapp as wa
from bot.channels.base import Button, OutboundMessage
from bot.engine.llm import LLMReply
from bot.main import Runtime, create_app
from bot.state import MemoryStore

GRAPH = "https://graph.facebook.com/v21.0"
TG = "https://api.telegram.org"


class RoutedCore(FakeCore):
    def __init__(self):
        super().__init__()
        self.channels = {
            ("whatsapp", "PN-BELLA"): {
                "company_id": "c1",
                "company_slug": "bella",
                "company_name": "Bella",
                "enabled": True,
                "external_id": "PN-BELLA",
                "credentials": {"access_token": "tok-bella"},
                "voice_replies_enabled": True,
            },
            ("whatsapp", "PN-OFF"): {
                "company_id": "c2",
                "company_slug": "off",
                "company_name": "Off",
                "enabled": False,
                "external_id": "PN-OFF",
                "credentials": {"access_token": "x"},
            },
            ("telegram", "bella"): {
                "company_id": "c1",
                "company_slug": "bella",
                "company_name": "Bella",
                "enabled": True,
                "external_id": "BellaBot",
                "credentials": {"bot_token": "123:abc", "webhook_secret": "tg-secret"},
            },
        }

    async def resolve_channel(self, channel, external_id=None, company_slug=None):
        from bot.core_client import CoreError

        data = self.channels.get((channel, external_id or company_slug))
        if not data:
            raise CoreError(404, "not_found", "no")
        return data


class EchoLLM:
    async def complete(self, messages, tools):
        return LLMReply(content=f"eco: {messages[-1]['content']}")


@pytest.fixture
async def setup():
    core = RoutedCore()
    runtime = Runtime(core=core, store=MemoryStore(), llm=EchoLLM(), http=httpx.AsyncClient())
    app = create_app(runtime)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot") as client:
        yield client, runtime, core


def wa_payload(pnid="PN-BELLA", text="hola", mid="wamid.1", kind="text"):
    msg = {"from": "56911112222", "id": mid, "timestamp": "1", "type": kind}
    if kind == "text":
        msg["text"] = {"body": text}
    elif kind == "audio":
        msg["audio"] = {"id": "MEDIA-1", "mime_type": "audio/ogg; codecs=opus", "voice": True}
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "56 2 2233", "phone_number_id": pnid},
                            "contacts": [{"profile": {"name": "María"}, "wa_id": "56911112222"}],
                            "messages": [msg],
                        },
                    }
                ],
            }
        ],
    }


def signed(body: dict, secret="app-secret"):
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, {"X-Hub-Signature-256": sig, "Content-Type": "application/json"}


async def test_whatsapp_verification_challenge(setup):
    client, *_ = setup
    r = await client.get(
        "/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "12345"},
    )
    assert r.status_code == 200 and r.text == "12345"
    r = await client.get(
        "/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"}
    )
    assert r.status_code == 403


@respx.mock
async def test_whatsapp_signed_message_is_answered_once(setup):
    client, runtime, core = setup
    sent = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={"messages": [{}]}))
    raw, headers = signed(wa_payload(text="hola"))
    for _ in range(2):  # Meta re-delivers the same message id
        r = await client.post("/webhooks/whatsapp", content=raw, headers=headers)
        assert r.status_code == 200
    await runtime.drain()
    bodies = [json.loads(c.request.content) for c in sent.calls]
    replies = [b for b in bodies if b.get("type") == "text"]
    assert len(replies) == 1 and replies[0]["text"]["body"] == "eco: hola" and replies[0]["to"] == "56911112222"
    assert sent.calls[0].request.headers["Authorization"] == "Bearer tok-bella"  # tenant's own token
    assert any(b.get("status") == "read" for b in bodies)
    assert core.calls[0] == ("identify", "whatsapp", "56911112222")


@respx.mock
async def test_whatsapp_rejects_bad_signature(setup):
    client, runtime, _ = setup
    route = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={}))
    raw, headers = signed(wa_payload(), secret="attacker")
    assert (await client.post("/webhooks/whatsapp", content=raw, headers=headers)).status_code == 401
    raw, _ = signed(wa_payload())
    assert (await client.post("/webhooks/whatsapp", content=raw)).status_code == 401
    await runtime.drain()
    assert not route.called


@respx.mock
async def test_disabled_and_unknown_numbers_are_ignored(setup):
    client, runtime, _ = setup
    route = respx.post(url__regex=rf"{GRAPH}/.*").mock(return_value=httpx.Response(200, json={}))
    for pnid in ("PN-OFF", "PN-UNKNOWN"):
        raw, headers = signed(wa_payload(pnid=pnid, mid=f"w-{pnid}"))
        assert (await client.post("/webhooks/whatsapp", content=raw, headers=headers)).status_code == 200
    await runtime.drain()
    assert not route.called


@respx.mock
async def test_status_callbacks_are_ignored(setup):
    client, runtime, _ = setup
    route = respx.post(url__regex=rf"{GRAPH}/.*").mock(return_value=httpx.Response(200, json={}))
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "PN-BELLA"},
                            "statuses": [{"id": "wamid.x", "status": "delivered"}],
                        },
                    }
                ]
            }
        ]
    }
    raw, headers = signed(payload)
    assert (await client.post("/webhooks/whatsapp", content=raw, headers=headers)).status_code == 200
    await runtime.drain()
    assert not route.called


@respx.mock
async def test_whatsapp_confirmation_buttons_payload(setup):
    client, runtime, core = setup

    class ProposeLLM:
        def __init__(self):
            self.n = 0

        async def complete(self, messages, tools):
            from conftest import slot_time

            from bot.engine.llm import ToolCall

            self.n += 1
            if self.n == 1:
                return LLMReply(
                    None,
                    [
                        ToolCall(
                            "c1",
                            "propose_booking",
                            json.dumps({"service_id": "s1", "starts_at": slot_time().isoformat()}),
                        )
                    ],
                )
            return LLMReply("Revisa y confirma 👇")

    runtime.engine.llm = ProposeLLM()
    sent = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={}))
    raw, headers = signed(wa_payload(text="reserva lunes 10", mid="w-2"))
    await client.post("/webhooks/whatsapp", content=raw, headers=headers)
    await runtime.drain()
    inter = [
        json.loads(c.request.content) for c in sent.calls if json.loads(c.request.content).get("type") == "interactive"
    ]
    assert len(inter) == 1
    buttons = inter[0]["interactive"]["action"]["buttons"]
    assert [b["reply"]["title"] for b in buttons] == ["✅ Confirmar", "❌ Cancelar"]
    assert "Resumen de tu reserva" in inter[0]["interactive"]["body"]["text"]

    # user taps "Confirmar" -> interactive button_reply webhook
    tap = wa_payload(mid="w-3")
    tap["entry"][0]["changes"][0]["value"]["messages"][0] = {
        "from": "56911112222",
        "id": "w-3",
        "type": "interactive",
        "interactive": {
            "type": "button_reply",
            "button_reply": {"id": buttons[0]["reply"]["id"], "title": "✅ Confirmar"},
        },
    }
    raw, headers = signed(tap)
    await client.post("/webhooks/whatsapp", content=raw, headers=headers)
    await runtime.drain()
    assert len(core.created) == 1
    last = json.loads(sent.calls[-1].request.content)
    assert "Reserva confirmada" in last["text"]["body"]


@respx.mock
async def test_whatsapp_voice_note_roundtrip(setup):
    client, runtime, _ = setup

    class STT:
        async def transcribe(self, audio):
            assert audio == b"OggS-incoming"
            return "hola por audio"

    class TTS:
        async def synthesize(self, text):
            return b"OggS-reply"

    runtime.engine.stt, runtime.engine.tts = STT(), TTS()
    respx.get(f"{GRAPH}/MEDIA-1").mock(return_value=httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/m1"}))
    respx.get("https://lookaside.fbsbx.com/m1").mock(return_value=httpx.Response(200, content=b"OggS-incoming"))
    upload = respx.post(f"{GRAPH}/PN-BELLA/media").mock(return_value=httpx.Response(200, json={"id": "UP-1"}))
    sent = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={}))
    raw, headers = signed(wa_payload(kind="audio", mid="w-audio"))
    await client.post("/webhooks/whatsapp", content=raw, headers=headers)
    await runtime.drain()
    bodies = [json.loads(c.request.content) for c in sent.calls]
    assert any(b.get("type") == "text" and b["text"]["body"] == "eco: hola por audio" for b in bodies)
    assert any(b.get("type") == "audio" and b["audio"]["id"] == "UP-1" for b in bodies)
    assert b"OggS-reply" in upload.calls[0].request.content


@respx.mock
async def test_telegram_secret_and_callback(setup):
    client, runtime, core = setup
    send = respx.post(f"{TG}/bot123:abc/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True}))
    answer = respx.post(f"{TG}/bot123:abc/answerCallbackQuery").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    update = {
        "update_id": 1,
        "message": {"message_id": 5, "from": {"id": 777, "first_name": "Ana"}, "chat": {"id": 777}, "text": "hola <b>"},
    }
    r = await client.post("/webhooks/telegram/bella", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "bad"})
    assert r.status_code == 401
    r = await client.post(
        "/webhooks/telegram/unknown", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"}
    )
    assert r.status_code == 404
    r = await client.post(
        "/webhooks/telegram/bella", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"}
    )
    assert r.status_code == 200
    await runtime.drain()
    body = json.loads(send.calls[0].request.content)
    assert body["chat_id"] == "777" and body["text"] == "eco: hola &lt;b&gt;" and body["parse_mode"] == "HTML"

    cb = {
        "update_id": 2,
        "callback_query": {
            "id": "cbq1",
            "from": {"id": 777},
            "message": {"chat": {"id": 777}},
            "data": "menu:services",
        },
    }
    await client.post("/webhooks/telegram/bella", json=cb, headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret"})
    await runtime.drain()
    assert answer.called
    assert "Masaje Relajante" in json.loads(send.calls[-1].request.content)["text"]


@respx.mock
async def test_internal_send_requires_key(setup):
    client, runtime, _ = setup
    sent = respx.post(f"{GRAPH}/PN-BELLA/messages").mock(return_value=httpx.Response(200, json={}))
    runtime.core.channels[("whatsapp", "bella")] = runtime.core.channels[("whatsapp", "PN-BELLA")]
    body = {"company_slug": "bella", "channel": "whatsapp", "chat_id": "569", "text": "Hola, soy Dani del equipo"}
    assert (await client.post("/internal/send", json=body)).status_code == 401
    r = await client.post("/internal/send", json=body, headers={"X-Internal-Api-Key": "ik"})
    assert r.status_code == 200
    assert json.loads(sent.calls[0].request.content)["text"]["body"] == "Hola, soy Dani del equipo"


# ------------------------------------------------------------------ pure formatting
def test_whatsapp_payload_limits():
    long_btn = OutboundMessage("Elige", buttons=[Button("a", "Una opción con título larguísimo"), Button("b", "B")])
    p = wa.build_payloads("569", long_btn)[0]
    assert p["interactive"]["type"] == "button"
    assert len(p["interactive"]["action"]["buttons"][0]["reply"]["title"]) <= 20

    many = OutboundMessage("Elige", buttons=[Button(f"o{i}", f"Opción {i}") for i in range(12)])
    p = wa.build_payloads("569", many)[0]
    assert p["interactive"]["type"] == "list" and len(p["interactive"]["action"]["sections"][0]["rows"]) == 10

    long_text = OutboundMessage("x" * 1500, buttons=[Button("a", "A")])
    ps = wa.build_payloads("569", long_text)
    assert [q["type"] for q in ps] == ["text", "interactive"]
    assert len(wa.build_payloads("569", OutboundMessage("y" * 9000))) == 3


def test_whatsapp_parse_variants():
    payload = wa_payload()
    v = payload["entry"][0]["changes"][0]["value"]
    v["messages"] += [
        {
            "from": "56911112222",
            "id": "i1",
            "type": "interactive",
            "interactive": {"type": "list_reply", "list_reply": {"id": "menu:services", "title": "Servicios"}},
        },
        {"from": "56911112222", "id": "img", "type": "image", "image": {"id": "x"}},
    ]
    msgs = [m for _, m in wa.parse_webhook(payload)]
    assert msgs[0].text == "hola" and msgs[0].display_name == "María"
    assert msgs[1].button_id == "menu:services"
    assert msgs[2].unsupported == "image"


def test_telegram_html_escaping_and_bold():
    assert tg.to_telegram_html("*Hola* <script>") == "<b>Hola</b> &lt;script&gt;"
    assert tg.verify_secret("abc", "abc") and not tg.verify_secret("abc", None) and not tg.verify_secret(None, "abc")
