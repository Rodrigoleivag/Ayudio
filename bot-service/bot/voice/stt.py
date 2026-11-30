"""Speech-to-text providers."""

import asyncio
import io
from typing import Protocol

import httpx

from ..config import get_settings
from ..logging_setup import get_logger
from .audio import duration_seconds

log = get_logger(__name__)


class SpeechToText(Protocol):
    async def transcribe(self, audio: bytes) -> str: ...


class TooLong(Exception):
    pass


class FasterWhisperSTT:
    """Local Whisper (CTranslate2). The model is loaded once per process and reused."""

    _model = None

    def __init__(self) -> None:
        self.s = get_settings()

    def _load(self):
        if FasterWhisperSTT._model is None:
            from faster_whisper import WhisperModel

            FasterWhisperSTT._model = WhisperModel(
                self.s.stt_model, device=self.s.stt_device, compute_type=self.s.stt_compute_type
            )
            log.info("whisper_loaded", model=self.s.stt_model)
        return FasterWhisperSTT._model

    async def transcribe(self, audio: bytes) -> str:
        if await duration_seconds(audio) > self.s.max_inbound_audio_seconds:
            raise TooLong()

        def _run() -> str:
            segments, _ = self._load().transcribe(
                io.BytesIO(audio), language=self.s.stt_language, vad_filter=True, beam_size=5
            )
            return " ".join(seg.text.strip() for seg in segments)

        return await asyncio.to_thread(_run)


class OpenAICompatibleSTT:
    """Any server exposing POST /audio/transcriptions (OpenAI Whisper API format)."""

    def __init__(self) -> None:
        self.s = get_settings()

    async def transcribe(self, audio: bytes) -> str:
        async with httpx.AsyncClient(timeout=60) as http:
            r = await http.post(
                f"{self.s.stt_base_url.rstrip('/')}/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.s.stt_api_key}"} if self.s.stt_api_key else {},
                data={"model": self.s.stt_model, "language": self.s.stt_language},
                files={"file": ("audio.ogg", audio, "audio/ogg")},
            )
            r.raise_for_status()
            return r.json().get("text", "")


class MockSTT:
    """Development only: pretends every voice note says the same thing."""

    def __init__(self, text: str = "Hola, quiero ver los servicios") -> None:
        self.text = text

    async def transcribe(self, audio: bytes) -> str:
        return self.text


def build_stt() -> SpeechToText | None:
    p = get_settings().stt_provider
    return {"faster_whisper": FasterWhisperSTT, "openai_compatible": OpenAICompatibleSTT, "mock": MockSTT}.get(
        p, lambda: None
    )()
