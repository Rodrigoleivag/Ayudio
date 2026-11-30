"""ffmpeg helpers. WhatsApp/Telegram voice notes must be OGG container + Opus codec, mono."""

import asyncio
import shutil


class AudioError(Exception):
    pass


async def ffmpeg(data: bytes, args: list[str], max_seconds: float = 60) -> bytes:
    if shutil.which("ffmpeg") is None:
        raise AudioError("ffmpeg is not installed")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        *args,
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), max_seconds)
    except TimeoutError as exc:
        proc.kill()
        raise AudioError("ffmpeg timeout") from exc
    if proc.returncode != 0:
        raise AudioError(err.decode(errors="ignore")[:300])
    return out


async def to_ogg_opus(data: bytes) -> bytes:
    return await ffmpeg(
        data, ["-vn", "-ac", "1", "-ar", "48000", "-c:a", "libopus", "-b:a", "32k", "-application", "voip", "-f", "ogg"]
    )


async def to_wav_16k(data: bytes) -> bytes:
    return await ffmpeg(data, ["-vn", "-ac", "1", "-ar", "16000", "-f", "wav"])


async def duration_seconds(data: bytes) -> float:
    """Best effort (used to reject very long voice notes)."""
    wav = await to_wav_16k(data)
    return max(0.0, (len(wav) - 44) / (16000 * 2))
