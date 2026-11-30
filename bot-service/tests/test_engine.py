"""Conversation engine: agent tool loop, confirmation gating, handoff, fallbacks, voice."""

import time
from datetime import datetime

import pytest
from conftest import TZ, slot_time

from bot.channels.base import ChannelContext, InboundMessage
from bot.engine.agent import trim_history
from bot.engine.conversation import ConversationEngine
from bot.state import MemoryStore

CTX = ChannelContext(channel="whatsapp", company_id="c1", company_slug="bella", company_name="Bella", credentials={})


def text(t, mid=None):
    return InboundMessage(
        channel="whatsapp", message_id=mid or f"m{time.time_ns()}", user_id="56911112222", chat_id="56911112222", text=t
    )


def press(button_id):
    return InboundMessage(
        channel="whatsapp",
        message_id=f"b{time.time_ns()}",
        user_id="56911112222",
        chat_id="56911112222",
        button_id=button_id,
    )


@pytest.fixture
def engine(core, llm):
    return ConversationEngine(core, MemoryStore(), llm)


async def _propose(engine, core, llm):
    start = slot_time(hour=10).isoformat()
    llm.add(
        ("tools", [("list_services", {})]),
        (
            "tools",
            [
                (
                    "check_availability",
                    {
                        "service_id": "s1",
                        "date": slot_time().date().isoformat(),
                        "time_from": "09:00",
                        "time_to": "13:00",
                    },
                )
            ],
        ),
        ("text", "Tengo lunes 10:00 u 11:00 con Carla. ¿Cuál prefieres?"),
    )
    out = await engine.handle(CTX, text("Quiero un masaje relajante el lunes en la mañana"))
    assert "10:00" in out[0].text and not out[0].buttons
    llm.add(
        ("tools", [("propose_booking", {"service_id": "s1", "starts_at": start, "professional_id": "p1"})]),
        ("text", "¡Perfecto! Revisa el resumen y confirma 👇"),
    )
    out = await engine.handle(CTX, text("A las 10 con Carla"))
    return out


async def test_booking_requires_explicit_confirmation(engine, core, llm):
    out = await _propose(engine, core, llm)
    msg = out[0]
    assert "*Resumen de tu reserva*" in msg.text and "$35.000" in msg.text and "Av. Providencia 1234" in msg.text
    assert [b.title for b in msg.buttons] == ["✅ Confirmar", "❌ Cancelar"]
    assert core.created == []  # nothing booked before the user confirms

    out = await engine.handle(CTX, press(msg.buttons[0].id))
    assert "Reserva confirmada" in out[0].text and "ABC00001" in out[0].text
    assert len(core.created) == 1
    created = core.created[0]
    assert created["client_id"] == "cl-1" and created["channel"] == "whatsapp"  # identity injected, not from LLM
    assert created["idempotency_key"].startswith("bot-")

    # double tap on the same button does not book twice
    out = await engine.handle(CTX, press(msg.buttons[0].id))
    assert "ya no está vigente" in out[0].text and len(core.created) == 1


async def test_text_yes_confirms_and_no_discards(engine, core, llm):
    await _propose(engine, core, llm)
    out = await engine.handle(CTX, text("Sí, confirmo"))
    assert "Reserva confirmada" in out[0].text and len(core.created) == 1

    await _propose(engine, core, llm)
    out = await engine.handle(CTX, text("no"))
    assert "no hice ningún cambio" in out[0].text and len(core.created) == 1


async def test_reject_button(engine, core, llm):
    out = await _propose(engine, core, llm)
    out = await engine.handle(CTX, press(out[0].buttons[1].id))
    assert "no hice ningún cambio" in out[0].text and core.created == []


async def test_every_llm_call_respects_tool_protocol_and_has_date(engine, core, llm):
    await _propose(engine, core, llm)
    await engine.handle(CTX, text("sí"))
    llm.add(("text", "¡De nada!"))
    await engine.handle(CTX, text("gracias"))
    # ScriptedLLM.validate_protocol ran on every call; additionally check content:
    system = llm.calls[-1][0]["content"]
    today = datetime.now(TZ).date().isoformat()
    assert today in system and "Bella Estética" in system
    roles = [m["role"] for m in llm.calls[-1][1:] if m["role"] != "tool"]
    # strict alternation between user turns (consecutive assistant messages only inside tool rounds)
    assert all(not (a == b == "user") for a, b in zip(roles, roles[1:]))
    assert llm.calls[-1][-1] == {"role": "user", "content": "gracias"}


async def test_incomplete_profile_is_reported_to_the_model(core, llm):
    core.client.update(email=None, missing_fields=["email"])
    engine = ConversationEngine(core, MemoryStore(), llm)
    llm.add(
        ("tools", [("propose_booking", {"service_id": "s1", "starts_at": slot_time().isoformat()})]),
        ("text", "Para reservar necesito tu email 😊"),
    )
    out = await engine.handle(CTX, text("Reserva el lunes a las 10"))
    assert out[0].text == "Para reservar necesito tu email 😊" and not out[0].buttons
    assert llm.last_tool_results()[0]["error"] == "client_profile_incomplete"
    assert llm.last_tool_results()[0]["missing"] == ["email"]
    # the model saves it, then proposes successfully
    llm.add(
        ("tools", [("update_my_profile", {"email": "maria@correo.cl"})]),
        ("tools", [("propose_booking", {"service_id": "s1", "starts_at": slot_time().isoformat()})]),
        ("text", "Listo, revisa el resumen"),
    )
    out = await engine.handle(CTX, text("maria@correo.cl"))
    assert out[0].buttons and core.client["email"] == "maria@correo.cl"


async def test_reschedule_and_cancel_flows(engine, core, llm):
    await _propose(engine, core, llm)
    await engine.handle(CTX, text("sí"))
    code = core.created[0]["code"]
    new = slot_time(day_offset=4, hour=16).isoformat()

    llm.add(
        ("tools", [("get_my_bookings", {})]),
        ("tools", [("propose_reschedule", {"booking_code": code, "new_starts_at": new})]),
        ("text", "Te dejo el cambio para confirmar"),
    )
    out = await engine.handle(CTX, text("Cámbiala para el martes a las 16"))
    assert "Cambio de hora" in out[0].text and out[0].buttons
    assert core.calls[-1][0] == "reschedule" and core.calls[-1][2]["dry_run"] is True  # preview only
    out = await engine.handle(CTX, press(out[0].buttons[0].id))
    assert "quedó para el martes 16:00" in out[0].text
    assert core.calls[-1] == ("reschedule", code, {"client_id": "cl-1", "starts_at": new})

    llm.add(("tools", [("propose_cancellation", {"booking_code": code, "reason": "viaje"})]), ("text", "¿Confirmas?"))
    out = await engine.handle(CTX, text("Mejor cancélala, me voy de viaje"))
    assert "Cancelar reserva" in out[0].text
    out = await engine.handle(CTX, text("si"))
    assert "quedó cancelada" in out[0].text and core.bookings[code]["status"] == "cancelled"


async def test_cannot_operate_on_someone_elses_booking(engine, core, llm):
    llm.add(
        ("tools", [("propose_cancellation", {"booking_code": "ZZZZ9999"})]),
        ("text", "No encuentro esa reserva a tu nombre."),
    )
    out = await engine.handle(CTX, text("cancela la reserva ZZZZ9999"))
    assert llm.last_tool_results()[0]["error"] == "booking_not_found" and not out[0].buttons


async def test_handoff_silences_bot_and_keeps_transcript(engine, core, llm):
    llm.add(("tools", [("request_human", {"summary": "Quiere reclamar por un servicio"})]))
    out = await engine.handle(CTX, text("quiero hablar con una persona, tengo un reclamo"))
    assert "equipo" in out[0].text and core.handoff["summary"] == "Quiere reclamar por un servicio"
    assert core.handoff["transcript"][-1]["text"].startswith("quiero hablar")
    out = await engine.handle(CTX, text("hola? sigo esperando"))
    assert out == [] and core.handoff_messages == ["hola? sigo esperando"]


async def test_llm_failure_falls_back_to_menu(engine, core, llm):
    llm.fail = True
    out = await engine.handle(CTX, text("hola"))
    assert [b.id for b in out[0].buttons] == ["menu:services", "menu:bookings", "menu:human"]
    out = await engine.handle(CTX, press("menu:services"))
    assert "Masaje Relajante — $35.000 (60 min)" in out[0].text


async def test_menu_mode_without_llm(core):
    engine = ConversationEngine(core, MemoryStore(), None)
    out = await engine.handle(CTX, text("hola"))
    assert "Bella Estética" in out[0].text and len(out[0].buttons) == 3
    out = await engine.handle(CTX, press("menu:human"))
    assert core.handoff is not None
    # the staff sees the messages exchanged before the handoff
    assert [m["text"] for m in core.handoff["transcript"]][:1] == ["hola"]
    assert core.handoff["transcript"][-1]["text"] == "menu:human"


async def test_pending_action_expires(engine, core, llm, monkeypatch):
    out = await _propose(engine, core, llm)
    state = await engine.store.get("conv:c1:whatsapp:56911112222")
    state["pending"]["expires_at"] = time.time() - 1
    await engine.store.set("conv:c1:whatsapp:56911112222", state, 60)
    out = await engine.handle(CTX, press(out[0].buttons[0].id))
    assert "ya no está vigente" in out[0].text and core.created == []


async def test_unknown_tool_and_bad_arguments_are_returned_to_model(engine, core, llm):
    llm.add(("tools", [("delete_everything", {}), ("check_availability", {"nope": 1})]), ("text", "ok"))
    await engine.handle(CTX, text("hola"))
    errors = [r["error"] for r in llm.last_tool_results()]
    assert errors == ["unknown_tool", "invalid_arguments"]


def test_trim_history_keeps_tool_pairs():
    h = []
    for i in range(10):
        h += [
            {"role": "user", "content": f"u{i}"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": f"t{i}"}]},
            {"role": "tool", "tool_call_id": f"t{i}", "content": "{}"},
            {"role": "assistant", "content": f"a{i}"},
        ]
    trimmed = trim_history(h, 7)
    assert trimmed[0]["role"] == "user" and len(trimmed) <= 7


class FakeSTT:
    def __init__(self):
        self.got = None

    async def transcribe(self, audio):
        self.got = audio
        return "quiero saber el precio del masaje"


class FakeTTS:
    def __init__(self):
        self.said = []

    async def synthesize(self, t):
        self.said.append(t)
        return b"OggS-fake"


async def test_voice_note_in_voice_reply_out(core, llm):
    stt, tts = FakeSTT(), FakeTTS()
    engine = ConversationEngine(core, MemoryStore(), llm, stt, tts)
    llm.add(("tools", [("list_services", {})]), ("text", "El *Masaje Relajante* cuesta $35.000 💆‍♀️"))
    msg = InboundMessage(channel="whatsapp", message_id="a1", user_id="569", chat_id="569", audio_ref="media-1")

    async def loader(ref):
        assert ref == "media-1"
        return b"OggS-audio"

    out = await engine.handle(CTX, msg, audio_loader=loader)
    assert stt.got == b"OggS-audio" and llm.calls[0][-1]["content"] == "quiero saber el precio del masaje"
    assert out[0].audio_ogg == b"OggS-fake"
    assert tts.said == ["El Masaje Relajante cuesta 35000 pesos."]  # cleaned for speech

    # company disabled voice replies -> text only
    llm.add(("text", "Claro"))
    ctx = ChannelContext(**{**CTX.__dict__, "voice_replies_enabled": False})
    out = await engine.handle(
        ctx,
        InboundMessage(channel="whatsapp", message_id="a2", user_id="569", chat_id="569", audio_ref="media-2"),
        audio_loader=loader,
    )
    assert out[0].audio_ogg is None


async def test_voice_without_stt_asks_to_write(core, llm):
    engine = ConversationEngine(core, MemoryStore(), llm, None, None)
    msg = InboundMessage(channel="whatsapp", message_id="a1", user_id="569", chat_id="569", audio_ref="x")
    out = await engine.handle(CTX, msg, audio_loader=None)
    assert "escribir" in out[0].text


async def test_per_user_rate_limit(core, llm, monkeypatch):
    from bot.config import get_settings

    monkeypatch.setattr(get_settings(), "rate_limit_messages", 2)
    engine = ConversationEngine(core, MemoryStore(), None)
    replies = [await engine.handle(CTX, text(f"hola {i}")) for i in range(4)]
    assert replies[0] and replies[1]
    assert "muchos mensajes" in replies[2][0].text
    assert replies[3] == []
    other = InboundMessage(channel="whatsapp", message_id="z", user_id="569999", chat_id="569999", text="hola")
    assert await engine.handle(CTX, other)  # other users are unaffected
