"""WhatsApp Cloud API adapter (Meta Graph API)."""

import hashlib
import hmac
from typing import Any

import httpx

from ..config import get_settings
from ..logging_setup import get_logger
from .base import ChannelContext, InboundMessage, OutboundMessage

log = get_logger(__name__)

BODY_LIMIT = 4096
INTERACTIVE_BODY_LIMIT = 1024
BUTTON_TITLE_LIMIT = 20
ROW_TITLE_LIMIT = 24
MAX_BUTTONS = 3
MAX_ROWS = 10


class TemplateError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def verify_signature(raw_body: bytes, header: str | None, app_secret: str) -> bool:
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def phone_number_ids(payload: dict[str, Any]) -> set[str]:
    ids = set()
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            pnid = change.get("value", {}).get("metadata", {}).get("phone_number_id")
            if pnid:
                ids.add(pnid)
    return ids


def parse_webhook(payload: dict[str, Any]) -> list[tuple[str, InboundMessage]]:
    """Returns (phone_number_id, message) for every user message; delivery statuses are ignored."""
    out: list[tuple[str, InboundMessage]] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "messages":
                continue
            value = change.get("value", {})
            pnid = value.get("metadata", {}).get("phone_number_id")
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts", [])}
            for m in value.get("messages", []):
                wa_id = m.get("from")
                msg = InboundMessage(
                    channel="whatsapp",
                    message_id=m.get("id", ""),
                    user_id=wa_id,
                    chat_id=wa_id,
                    display_name=names.get(wa_id),
                )
                kind = m.get("type")
                if kind == "text":
                    msg.text = (m.get("text") or {}).get("body", "")
                elif kind == "interactive":
                    inter = m.get("interactive") or {}
                    reply = inter.get("button_reply") or inter.get("list_reply") or {}
                    msg.button_id, msg.text = reply.get("id"), reply.get("title")
                elif kind == "button":  # quick-reply button of a template message
                    b = m.get("button") or {}
                    msg.button_id, msg.text = b.get("payload"), b.get("text")
                elif kind == "audio":
                    msg.audio_ref = (m.get("audio") or {}).get("id")
                else:
                    msg.unsupported = kind or "unknown"
                if pnid and wa_id:
                    out.append((pnid, msg))
    return out


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def build_payloads(to: str, msg: OutboundMessage) -> list[dict[str, Any]]:
    """Translate a channel-independent message into one or more Cloud API payloads."""
    base = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
    payloads: list[dict[str, Any]] = []
    text = msg.text.strip()
    if msg.buttons:
        body = text or "Elige una opción:"
        if len(body) > INTERACTIVE_BODY_LIMIT:  # long text first, then a short interactive prompt
            payloads.append({**base, "type": "text", "text": {"preview_url": False, "body": _clip(body, BODY_LIMIT)}})
            body = "Elige una opción:"
        if len(msg.buttons) <= MAX_BUTTONS:
            interactive = {
                "type": "button",
                "body": {"text": body},
                "action": {
                    "buttons": [
                        {"type": "reply", "reply": {"id": b.id, "title": _clip(b.title, BUTTON_TITLE_LIMIT)}}
                        for b in msg.buttons
                    ]
                },
            }
        else:
            interactive = {
                "type": "list",
                "body": {"text": body},
                "action": {
                    "button": _clip(msg.list_title, BUTTON_TITLE_LIMIT),
                    "sections": [
                        {
                            "title": "Opciones",
                            "rows": [
                                {
                                    "id": b.id,
                                    "title": _clip(b.title, ROW_TITLE_LIMIT),
                                    **({"description": _clip(b.title, 72)} if len(b.title) > ROW_TITLE_LIMIT else {}),
                                }
                                for b in msg.buttons[:MAX_ROWS]
                            ],
                        }
                    ],
                },
            }
        payloads.append({**base, "type": "interactive", "interactive": interactive})
    elif text:
        for i in range(0, len(text), BODY_LIMIT):
            payloads.append({**base, "type": "text", "text": {"preview_url": False, "body": text[i : i + BODY_LIMIT]}})
    return payloads


class WhatsAppSender:
    def __init__(self, ctx: ChannelContext, http: httpx.AsyncClient | None = None):
        self.ctx = ctx
        self.pnid = ctx.external_id
        self.token = ctx.credentials.get("access_token", "")
        self.base = get_settings().whatsapp_graph_base
        self._http = http or httpx.AsyncClient(timeout=30)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def send(self, to: str, msg: OutboundMessage) -> None:
        for payload in build_payloads(to, msg):
            r = await self._http.post(f"{self.base}/{self.pnid}/messages", json=payload, headers=self._headers())
            if r.status_code >= 400:
                log.error(
                    "whatsapp_send_failed", status=r.status_code, body=r.text[:500], company=self.ctx.company_slug
                )
                r.raise_for_status()
        if msg.audio_ogg:
            await self.send_audio(to, msg.audio_ogg)

    async def send_template(
        self, to: str, name: str, language: str, body_params: list[str], button_payloads: list[str]
    ) -> dict:
        """Business-initiated message (allowed outside the 24 h window) using a Meta-approved template."""
        components: list[dict] = []
        if body_params:
            components.append({"type": "body", "parameters": [{"type": "text", "text": p} for p in body_params]})
        for i, payload in enumerate(button_payloads):
            components.append(
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": str(i),
                    "parameters": [{"type": "payload", "payload": payload}],
                }
            )
        body = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "template",
            "template": {"name": name, "language": {"code": language}, "components": components},
        }
        r = await self._http.post(f"{self.base}/{self.pnid}/messages", json=body, headers=self._headers())
        if r.status_code >= 400:
            try:
                detail = r.json().get("error", {}).get("message", r.text[:300])
            except ValueError:
                detail = r.text[:300]
            raise TemplateError(r.status_code, detail)
        return r.json()

    async def send_audio(self, to: str, ogg: bytes) -> None:
        up = await self._http.post(
            f"{self.base}/{self.pnid}/media",
            headers=self._headers(),
            data={"messaging_product": "whatsapp", "type": "audio/ogg"},
            files={"file": ("reply.ogg", ogg, "audio/ogg")},
        )
        up.raise_for_status()
        media_id = up.json()["id"]
        r = await self._http.post(
            f"{self.base}/{self.pnid}/messages",
            headers=self._headers(),
            json={
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "audio",
                "audio": {"id": media_id},
            },
        )
        r.raise_for_status()

    async def mark_read(self, message_id: str) -> None:
        try:
            await self._http.post(
                f"{self.base}/{self.pnid}/messages",
                headers=self._headers(),
                json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id},
            )
        except httpx.HTTPError:
            pass  # cosmetic

    async def download_media(self, media_id: str) -> bytes:
        meta = await self._http.get(f"{self.base}/{media_id}", headers=self._headers())
        meta.raise_for_status()
        r = await self._http.get(meta.json()["url"], headers=self._headers())
        r.raise_for_status()
        return r.content
