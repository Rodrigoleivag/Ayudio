"""Text-to-speech providers. Output: OGG/Opus bytes ready to send as a voice note."""

import asyncio
import io
import re
import wave
from typing import Protocol

import httpx

from ..config import get_settings
from .audio import to_ogg_opus

# Emoji, symbols, variation selectors, zero-width joiner and keycap combiners.
_EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\ufe00-\ufe0f\u200d\u20e3]")


def clean_for_speech(text: str) -> str:
    """Remove formatting that sounds bad when read aloud."""
    t = re.sub(r"https?://\S+", "", text)
    t = t.replace("*", "").replace("•", "").replace("_", " ")
    t = _EMOJI.sub("", t)
    t = re.sub(r"\$(\d{1,3}(?:\.\d{3})+)", lambda m: m.group(1).replace(".", "") + " pesos", t)
    t = re.sub(r"([.!?:])?\s*\n+\s*", lambda m: (m.group(1) or ".") + " ", t)
    t = re.sub(r"\s+([.,!?])", r"\1", t)
    return re.sub(r"\s{2,}", " ", t).strip(" .") + "."


class TextToSpeech(Protocol):
    async def synthesize(self, text: str) -> bytes: ...


class PiperTTS:
    """Local neural TTS (https://github.com/rhasspy/piper). Choose a Spanish voice (.onnx + .onnx.json)."""

    _voice = None

    def __init__(self) -> None:
        self.s = get_settings()
        if not self.s.tts_piper_model:
            raise RuntimeError("TTS_PIPER_MODEL is required for the piper provider")

    def _load(self):
        if PiperTTS._voice is None:
            from piper import PiperVoice

            PiperTTS._voice = PiperVoice.load(self.s.tts_piper_model)
        return PiperTTS._voice

    async def synthesize(self, text: str) -> bytes:
        def _run() -> bytes:
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav:
                self._load().synthesize(text, wav)
            return buf.getvalue()

        return await to_ogg_opus(await asyncio.to_thread(_run))


class OpenAICompatibleTTS:
    """Any server exposing POST /audio/speech (OpenAI TTS API format)."""

    def __init__(self) -> None:
        self.s = get_settings()

    async def synthesize(self, text: str) -> bytes:
        async with httpx.AsyncClient(timeout=60) as http:
            r = await http.post(
                f"{self.s.tts_base_url.rstrip('/')}/audio/speech",
                headers={"Authorization": f"Bearer {self.s.tts_api_key}"} if self.s.tts_api_key else {},
                json={"model": self.s.tts_model, "voice": self.s.tts_voice, "input": text, "response_format": "opus"},
            )
            r.raise_for_status()
            return await to_ogg_opus(r.content)  # normalise container/bitrate


def build_tts() -> TextToSpeech | None:
    p = get_settings().tts_provider
    if p == "piper":
        return PiperTTS()
    if p == "openai_compatible":
        return OpenAICompatibleTTS()
    return None
