"""Telegram Bot API adapter (webhook mode, one bot per company)."""

import hmac
import html
import re
from typing import Any

import httpx

from ..config import get_settings
from ..logging_setup import get_logger
from .base import ChannelContext, InboundMessage, OutboundMessage

log = get_logger(__name__)
TEXT_LIMIT = 4096


def verify_secret(header: str | None, expected: str | None) -> bool:
    """Telegram echoes the secret_token given to setWebhook verbatim in this header (no HMAC)."""
    return bool(header and expected and hmac.compare_digest(header.encode(), expected.encode()))


def parse_update(update: dict[str, Any]) -> InboundMessage | None:
    if cq := update.get("callback_query"):
        user = cq.get("from") or {}
        chat = ((cq.get("message") or {}).get("chat") or {}).get("id", user.get("id"))
        return InboundMessage(
            channel="telegram",
            message_id=f"cb-{cq.get('id')}",
            user_id=str(user.get("id")),
            chat_id=str(chat),
            button_id=cq.get("data"),
            display_name=user.get("first_name"),
            callback_query_id=cq.get("id"),
        )
    m = update.get("message")
    if not m:
        return None
    user = m.get("from") or {}
    msg = InboundMessage(
        channel="telegram",
        message_id=str(m.get("message_id")),
        user_id=str(user.get("id")),
        chat_id=str((m.get("chat") or {}).get("id")),
        display_name=user.get("first_name"),
    )
    if "text" in m:
        text = m["text"]
        if text.startswith("/start"):
            text = "Hola"
        msg.text = text
    elif "voice" in m or "audio" in m:
        msg.audio_ref = (m.get("voice") or m.get("audio"))["file_id"]
    else:
        msg.unsupported = next((k for k in ("photo", "sticker", "video", "document", "location") if k in m), "unknown")
    return msg


_BOLD = re.compile(r"\*(?!\s)([^*\n]+?)(?<!\s)\*")


def to_telegram_html(text: str) -> str:
    """Escape user/LLM text and turn WhatsApp-style *bold* into <b>bold</b>."""
    return _BOLD.sub(r"<b>\1</b>", html.escape(text, quote=False))


class TelegramSender:
    def __init__(self, ctx: ChannelContext, http: httpx.AsyncClient | None = None):
        self.ctx = ctx
        token = ctx.credentials.get("bot_token", "")
        base = get_settings().telegram_api_base
        self.api = f"{base}/bot{token}"
        self.file_api = f"{base}/file/bot{token}"
        self._http = http or httpx.AsyncClient(timeout=30)

    async def _call(self, method: str, **kw) -> dict:
        r = await self._http.post(f"{self.api}/{method}", **kw)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code >= 400 or not body.get("ok", False):
            log.error("telegram_api_error", method=method, status=r.status_code, body=str(body)[:300])
            raise httpx.HTTPStatusError(f"telegram {method} failed", request=r.request, response=r)
        return body

    async def send(self, chat_id: str, msg: OutboundMessage) -> None:
        text = msg.text.strip() or ("Elige una opción:" if msg.buttons else "")
        chunks = [text[i : i + TEXT_LIMIT] for i in range(0, len(text), TEXT_LIMIT)] or [""]
        for i, chunk in enumerate(chunks):
            if not chunk:
                continue
            payload: dict[str, Any] = {
                "chat_id": chat_id,
                "text": to_telegram_html(chunk),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if msg.buttons and i == len(chunks) - 1:
                payload["reply_markup"] = {
                    "inline_keyboard": [[{"text": b.title, "callback_data": b.id[:64]}] for b in msg.buttons]
                }
            await self._call("sendMessage", json=payload)
        if msg.audio_ogg:
            await self._call(
                "sendVoice", data={"chat_id": chat_id}, files={"voice": ("reply.ogg", msg.audio_ogg, "audio/ogg")}
            )

    async def answer_callback(self, callback_query_id: str) -> None:
        try:
            await self._call("answerCallbackQuery", json={"callback_query_id": callback_query_id})
        except httpx.HTTPError:
            pass

    async def download_file(self, file_id: str) -> bytes:
        info = await self._call("getFile", json={"file_id": file_id})
        r = await self._http.get(f"{self.file_api}/{info['result']['file_path']}")
        r.raise_for_status()
        return r.content
