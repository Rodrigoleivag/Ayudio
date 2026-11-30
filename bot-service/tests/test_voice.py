"""Voice pipeline: real ffmpeg conversions + provider HTTP contracts (models themselves are external)."""

import io
import json
import math
import shutil
import struct
import wave

import httpx
import pytest
import respx

from bot.channels.base import ChannelContext, InboundMessage
from bot.engine.conversation import ConversationEngine
from bot.state import MemoryStore
from bot.voice import audio
from bot.voice.stt import FasterWhisperSTT, OpenAICompatibleSTT, TooLong
from bot.voice.tts import OpenAICompatibleTTS

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def sine_wav(seconds=2.0, rate=22050, freq=440.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate)))
                for i in range(int(seconds * rate))
            )
        )
    return buf.getvalue()


async def test_wav_to_whatsapp_voice_note_format():
    ogg = await audio.to_ogg_opus(sine_wav())
    assert ogg[:4] == b"OggS" and b"OpusHead" in ogg[:200]  # Ogg container + Opus codec
    assert 5_000 < len(ogg) < 40_000  # ~32 kbps mono
    assert abs(await audio.duration_seconds(ogg) - 2.0) < 0.15


async def test_invalid_audio_raises():
    with pytest.raises(audio.AudioError):
        await audio.to_ogg_opus(b"not audio at all")


async def test_faster_whisper_rejects_long_audio(monkeypatch):
    from bot.config import get_settings

    monkeypatch.setattr(get_settings(), "max_inbound_audio_seconds", 1)
    with pytest.raises(TooLong):
        await FasterWhisperSTT().transcribe(await audio.to_ogg_opus(sine_wav(seconds=2)))


async def test_long_voice_note_gets_a_helpful_reply(core, llm):
    class LongSTT:
        async def transcribe(self, data):
            raise TooLong()

    engine = ConversationEngine(core, MemoryStore(), llm, LongSTT(), None)
    ctx = ChannelContext(channel="whatsapp", company_id="c1", company_slug="b", company_name="B", credentials={})
    msg = InboundMessage(channel="whatsapp", message_id="v", user_id="1", chat_id="1", audio_ref="m")

    async def loader(_):
        return b"x"

    out = await engine.handle(ctx, msg, audio_loader=loader)
    assert "muy largo" in out[0].text


@respx.mock
async def test_openai_compatible_stt_contract(monkeypatch):
    from bot.config import get_settings

    s = get_settings()
    for k, v in {"stt_base_url": "https://stt.example/v1", "stt_api_key": "k", "stt_model": "whisper-large-v3"}.items():
        monkeypatch.setattr(s, k, v)
    route = respx.post("https://stt.example/v1/audio/transcriptions").mock(
        return_value=httpx.Response(200, json={"text": "hola quiero una hora"})
    )
    assert await OpenAICompatibleSTT().transcribe(b"OggS...") == "hola quiero una hora"
    req = route.calls[0].request
    assert (
        req.headers["Authorization"] == "Bearer k"
        and b'name="model"' in req.content
        and b"whisper-large-v3" in req.content
    )
    assert b'name="language"' in req.content and b'filename="audio.ogg"' in req.content


@respx.mock
async def test_openai_compatible_tts_contract_outputs_ogg_opus(monkeypatch):
    from bot.config import get_settings

    s = get_settings()
    for k, v in {"tts_base_url": "https://tts.example/v1", "tts_model": "tts-1", "tts_voice": "nova"}.items():
        monkeypatch.setattr(s, k, v)
    mp3_like = sine_wav(1.0)  # the remote may return any format; we normalise it
    route = respx.post("https://tts.example/v1/audio/speech").mock(return_value=httpx.Response(200, content=mp3_like))
    ogg = await OpenAICompatibleTTS().synthesize("Hola, tu reserva está confirmada.")
    body = json.loads(route.calls[0].request.content)
    assert body == {
        "model": "tts-1",
        "voice": "nova",
        "input": "Hola, tu reserva está confirmada.",
        "response_format": "opus",
    }
    assert ogg[:4] == b"OggS" and b"OpusHead" in ogg[:200]
