"""bot-service HTTP entry point: multi-tenant webhooks for WhatsApp and Telegram."""

import asyncio
import hmac
import json
import time
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel

from .channels import telegram as tg
from .channels import whatsapp as wa
from .channels.base import ChannelContext, InboundMessage, OutboundMessage
from .config import get_settings
from .core_client import CoreClient, CoreError
from .engine.conversation import ConversationEngine
from .engine.llm import build_llm
from .logging_setup import configure_logging, get_logger
from .state import MemoryStore, RedisStore
from .voice.stt import build_stt
from .voice.tts import build_tts

log = get_logger(__name__)


class Runtime:
    """Process-wide dependencies (overridable in tests)."""

    def __init__(
        self,
        core: CoreClient | None = None,
        store=None,
        llm=None,
        stt=None,
        tts=None,
        http: httpx.AsyncClient | None = None,
    ):
        s = get_settings()
        self.core = core or CoreClient()
        self.store = store or (RedisStore(s.redis_url) if s.redis_url else MemoryStore())
        self.http = http or httpx.AsyncClient(timeout=30)
        self.engine = ConversationEngine(self.core, self.store, llm, stt, tts)
        self.tasks: set[asyncio.Task] = set()
        self._resolve_cache: dict[tuple, tuple[float, dict | None]] = {}

    async def resolve(
        self, channel: str, *, external_id: str | None = None, company_slug: str | None = None
    ) -> dict | None:
        key = (channel, external_id, company_slug)
        hit = self._resolve_cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        try:
            data = await self.core.resolve_channel(channel, external_id=external_id, company_slug=company_slug)
        except CoreError as e:
            if e.status != 404:
                raise
            data = None
        self._resolve_cache[key] = (time.monotonic() + 30, data)
        return data

    def spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def drain(self) -> None:
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)


def _ctx(channel: str, data: dict) -> ChannelContext:
    return ChannelContext(
        channel=channel,
        company_id=str(data["company_id"]),
        company_slug=data["company_slug"],
        company_name=data["company_name"],
        credentials=data.get("credentials") or {},
        external_id=data.get("external_id"),
        voice_replies_enabled=data.get("voice_replies_enabled", True),
    )


def create_app(runtime: Runtime | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging()
        if app.state.runtime is None:
            app.state.runtime = Runtime(llm=build_llm(), stt=build_stt(), tts=build_tts())
        yield
        await app.state.runtime.drain()

    app = FastAPI(title="Ayudio Bot Service", version="1.0.0", lifespan=lifespan)
    app.state.runtime = runtime

    def rt() -> Runtime:
        return app.state.runtime

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    # ------------------------------------------------------------------ WhatsApp
    @app.get("/webhooks/whatsapp")
    async def whatsapp_verify(
        mode: str = Query(alias="hub.mode", default=""),
        token: str = Query(alias="hub.verify_token", default=""),
        challenge: str = Query(alias="hub.challenge", default=""),
    ):
        expected = get_settings().whatsapp_verify_token
        if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
            return Response(content=challenge, media_type="text/plain")
        raise HTTPException(403, "verification failed")

    @app.post("/webhooks/whatsapp")
    async def whatsapp_webhook(request: Request, x_hub_signature_256: str | None = Header(default=None)):
        s = get_settings()
        raw = await request.body()
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(400, "invalid json") from exc

        routed: dict[str, dict] = {}
        for pnid in wa.phone_number_ids(payload):
            data = await rt().resolve("whatsapp", external_id=pnid)
            if data:
                routed[pnid] = data
        # Signature: platform app secret, or each company's own app secret (companies with their own Meta app).
        if not s.whatsapp_allow_unsigned:
            if s.whatsapp_app_secret:
                valid = wa.verify_signature(raw, x_hub_signature_256, s.whatsapp_app_secret)
            else:
                secrets_ = {(d.get("credentials") or {}).get("app_secret") for d in routed.values()}
                valid = (
                    bool(routed)
                    and None not in secrets_
                    and all(wa.verify_signature(raw, x_hub_signature_256, sec) for sec in secrets_)
                )
            if not valid:
                raise HTTPException(401, "invalid signature")

        for pnid, msg in wa.parse_webhook(payload):
            data = routed.get(pnid)
            if not data:
                log.warning("whatsapp_unknown_number", phone_number_id=pnid)
                continue
            if not data["enabled"]:
                log.info("whatsapp_channel_disabled", company=data["company_slug"])
                continue
            if not await rt().store.first_seen(f"dedup:wa:{msg.message_id}", 48 * 3600):
                continue  # Meta retries deliveries; process each message once
            rt().spawn(_process_whatsapp(rt(), _ctx("whatsapp", data), msg))
        return {"status": "ok"}

    # ------------------------------------------------------------------ Telegram
    @app.post("/webhooks/telegram/{company_slug}")
    async def telegram_webhook(
        company_slug: str, request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)
    ):
        data = await rt().resolve("telegram", company_slug=company_slug)
        if not data:
            raise HTTPException(404, "unknown company")
        if not tg.verify_secret(x_telegram_bot_api_secret_token, (data.get("credentials") or {}).get("webhook_secret")):
            raise HTTPException(401, "invalid secret token")
        if not data["enabled"]:
            return {"status": "ignored"}
        msg = tg.parse_update(await request.json())
        if msg and await rt().store.first_seen(f"dedup:tg:{company_slug}:{msg.message_id}", 48 * 3600):
            rt().spawn(_process_telegram(rt(), _ctx("telegram", data), msg))
        return {"status": "ok"}

    # ------------------------------------------------------------------ human replies (called by core-service)
    class SendIn(BaseModel):
        company_slug: str
        channel: str
        chat_id: str
        text: str

    @app.post("/internal/send")
    async def internal_send(body: SendIn, x_internal_api_key: str = Header(default="")):
        if not hmac.compare_digest(x_internal_api_key.encode(), get_settings().internal_api_key.encode()):
            raise HTTPException(401, "invalid internal key")
        data = await rt().resolve(body.channel, company_slug=body.company_slug)
        if not data or not data["enabled"]:
            raise HTTPException(409, "channel not enabled")
        ctx = _ctx(body.channel, data)
        sender = wa.WhatsAppSender(ctx, rt().http) if body.channel == "whatsapp" else tg.TelegramSender(ctx, rt().http)
        await sender.send(body.chat_id, OutboundMessage(body.text))
        return {"status": "sent"}

    class TemplateIn(BaseModel):
        company_slug: str
        to: str
        template: str
        language: str = "es"
        body_params: list[str] = []
        button_payloads: list[str] = []

    @app.post("/internal/send-template")
    async def internal_send_template(body: TemplateIn, x_internal_api_key: str = Header(default="")):
        if not hmac.compare_digest(x_internal_api_key.encode(), get_settings().internal_api_key.encode()):
            raise HTTPException(401, "invalid internal key")
        data = await rt().resolve("whatsapp", company_slug=body.company_slug)
        if not data or not data["enabled"]:
            raise HTTPException(409, "whatsapp not enabled for this company")
        sender = wa.WhatsAppSender(_ctx("whatsapp", data), rt().http)
        try:
            result = await sender.send_template(
                body.to, body.template, body.language, body.body_params, body.button_payloads
            )
        except wa.TemplateError as exc:
            raise HTTPException(502, f"WhatsApp: {exc.detail}") from exc
        return {"status": "sent", "message_id": (result.get("messages") or [{}])[0].get("id")}

    return app


async def _process_whatsapp(rt: Runtime, ctx: ChannelContext, msg: InboundMessage) -> None:
    sender = wa.WhatsAppSender(ctx, rt.http)
    try:
        await sender.mark_read(msg.message_id)
        replies = await rt.engine.handle(ctx, msg, audio_loader=sender.download_media)
        for reply in replies:
            await sender.send(msg.chat_id, reply)
    except Exception as exc:  # noqa: BLE001 - never crash the worker task
        log.exception("whatsapp_processing_failed", company=ctx.company_slug, error=str(exc))
        await _safe_apology(sender, msg.chat_id)


async def _process_telegram(rt: Runtime, ctx: ChannelContext, msg: InboundMessage) -> None:
    sender = tg.TelegramSender(ctx, rt.http)
    try:
        if msg.callback_query_id:
            await sender.answer_callback(msg.callback_query_id)
        replies = await rt.engine.handle(ctx, msg, audio_loader=sender.download_file)
        for reply in replies:
            await sender.send(msg.chat_id, reply)
    except Exception as exc:  # noqa: BLE001
        log.exception("telegram_processing_failed", company=ctx.company_slug, error=str(exc))
        await _safe_apology(sender, msg.chat_id)


async def _safe_apology(sender: Any, chat_id: str) -> None:
    try:
        await sender.send(chat_id, OutboundMessage("Uy, tuve un problema técnico 🙏 ¿Me lo repites en un momento?"))
    except Exception as exc:  # noqa: BLE001 - the channel itself is failing; nothing else to do
        log.warning("apology_not_delivered", error=str(exc))


app = create_app()
