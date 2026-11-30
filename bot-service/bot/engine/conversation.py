"""Channel-independent conversation engine: one inbound message -> list of outbound messages."""

import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from zoneinfo import ZoneInfo

from ..channels.base import Button, ChannelContext, InboundMessage, OutboundMessage
from ..config import get_settings
from ..core_client import CoreClient, CoreError
from ..logging_setup import get_logger
from ..state import StateStore
from ..voice.stt import SpeechToText, TooLong
from ..voice.tts import TextToSpeech, clean_for_speech
from . import format as fmt
from .agent import run_agent, trim_history
from .intents import is_affirmative, is_negative
from .llm import LLM, LLMUnavailable
from .prompts import build_system_prompt
from .tools import ToolContext

log = get_logger(__name__)

MENU_BUTTONS = [
    Button("menu:services", "Servicios y precios"),
    Button("menu:bookings", "Mis reservas"),
    Button("menu:human", "Hablar con persona"),
]

AudioLoader = Callable[[str], Awaitable[bytes]]


class ConversationEngine:
    def __init__(
        self,
        core: CoreClient,
        store: StateStore,
        llm: LLM | None,
        stt: SpeechToText | None = None,
        tts: TextToSpeech | None = None,
    ):
        self.core, self.store, self.llm, self.stt, self.tts = core, store, llm, stt, tts
        self.s = get_settings()
        self._ctx_cache: dict[str, tuple[float, dict]] = {}

    # ------------------------------------------------------------------ helpers
    async def _company_context(self, company_id: str) -> dict:
        hit = self._ctx_cache.get(company_id)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        ctx = await self.core.context(company_id)
        self._ctx_cache[company_id] = (time.monotonic() + 60, ctx)
        return ctx

    @staticmethod
    def _key(ctx: ChannelContext, msg: InboundMessage) -> str:
        return f"conv:{ctx.company_id}:{ctx.channel}:{msg.user_id}"

    def _confirm_buttons(self, token: str) -> list[Button]:
        return [Button(f"confirm:{token}", "✅ Confirmar"), Button(f"reject:{token}", "❌ Cancelar")]

    # ------------------------------------------------------------------ entry point
    async def handle(
        self, ctx: ChannelContext, msg: InboundMessage, audio_loader: AudioLoader | None = None
    ) -> list[OutboundMessage]:
        key = self._key(ctx, msg)
        async with self.store.lock(key):
            return await self._handle_locked(ctx, msg, key, audio_loader)

    async def _handle_locked(self, ctx, msg, key, audio_loader) -> list[OutboundMessage]:
        handoff = await self.core.active_handoff(ctx.company_id, ctx.channel, msg.user_id)
        if handoff["active"]:
            # A human is handling this conversation: stay silent, but keep the transcript for the admin.
            if msg.text or msg.button_id:
                await self.core.append_handoff_message(ctx.company_id, handoff["id"], msg.text or msg.button_id)
            return []

        count = await self.store.hit(f"rate:{key}", self.s.rate_limit_window_seconds)
        if count > self.s.rate_limit_messages:
            if count == self.s.rate_limit_messages + 1:  # tell the user once, then stay quiet
                return [
                    OutboundMessage(
                        "Estoy recibiendo muchos mensajes 🙏 Dame unos minutos y seguimos, "
                        "o escribe «persona» si necesitas ayuda del equipo."
                    )
                ]
            return []

        state = await self.store.get(key) or {"history": [], "pending": None}
        ident = await self.core.identify(ctx.company_id, ctx.channel, msg.user_id, display_name=msg.display_name)
        client = ident["client"]
        company_ctx = await self._company_context(ctx.company_id)

        from_voice = False
        text = (msg.text or "").strip()
        if msg.unsupported:
            return [OutboundMessage("Por ahora solo puedo leer mensajes de texto y notas de voz 🙂")]
        if msg.audio_ref:
            try:
                text = await self._transcribe(msg, audio_loader)
            except TooLong:
                return [
                    OutboundMessage(
                        f"El audio es muy largo 🙈 ¿Me envías uno de menos de "
                        f"{self.s.max_inbound_audio_seconds // 60} minutos o me lo escribes?"
                    )
                ]
            if text is None:
                return [OutboundMessage("No pude escuchar bien el audio 🙏 ¿Me lo puedes escribir?")]
            from_voice = True

        out = await self._dispatch(ctx, msg, state, client, company_ctx, text)
        state["history"] = trim_history(state["history"], self.s.history_max_messages)
        await self.store.set(key, state, self.s.conversation_ttl_hours * 3600)

        if from_voice and out and ctx.voice_replies_enabled and self.tts is not None:
            speech = clean_for_speech(out[-1].text)
            if speech and len(speech) <= self.s.tts_max_chars:
                try:
                    out[-1].audio_ogg = await self.tts.synthesize(speech)
                except Exception as exc:  # noqa: BLE001 - voice is best-effort, text is always sent
                    log.warning("tts_failed", error=str(exc))
        return out

    async def _transcribe(self, msg: InboundMessage, audio_loader: AudioLoader | None) -> str | None:
        if self.stt is None or audio_loader is None:
            return None
        try:
            audio = await audio_loader(msg.audio_ref)
            if len(audio) > 16 * 1024 * 1024:  # WhatsApp's own limit for audio media
                raise TooLong()
            text = (await self.stt.transcribe(audio)).strip()
            return text or None
        except TooLong:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("stt_failed", error=str(exc))
            return None

    # ------------------------------------------------------------------ routing
    async def _dispatch(self, ctx, msg, state, client, company_ctx, text) -> list[OutboundMessage]:
        pending = state.get("pending")
        if pending and pending["expires_at"] < time.time():
            state["pending"] = pending = None

        button = msg.button_id or ""
        if button.startswith(("confirm:", "reject:")):
            action, token = button.split(":", 1)
            if not pending or pending["token"] != token:
                return [OutboundMessage("Esa confirmación ya no está vigente. ¿Quieres que lo revisemos de nuevo?")]
            if action == "reject":
                return [self._drop_pending(state, "Listo, no hice ningún cambio. ¿Te ayudo con algo más?")]
            return [await self._execute_pending(ctx, state, client, company_ctx)]
        if pending and text and not button:
            if is_affirmative(text):
                return [await self._execute_pending(ctx, state, client, company_ctx)]
            if is_negative(text):
                return [self._drop_pending(state, "Listo, no hice ningún cambio. ¿Te ayudo con algo más?")]
            state["pending"] = None  # any other message means the user moved on

        if button.startswith("rem:"):
            return await self._reminder_reply(ctx, msg, state, client, company_ctx, button)
        if button.startswith("menu:"):
            # Record menu turns too, so a later handoff transcript shows the whole conversation.
            state["history"].append({"role": "user", "content": msg.text or button})
            out = await self._menu(ctx, msg, state, client, button.split(":", 1)[1])
            state["history"].append({"role": "assistant", "content": out[0].text})
            return out
        if not text:
            return [OutboundMessage("¿En qué te puedo ayudar?", buttons=MENU_BUTTONS)]
        if self.llm is None:
            reply = self._greeting_menu(company_ctx)
            state["history"] += [{"role": "user", "content": text}, {"role": "assistant", "content": reply.text}]
            return [reply]
        return await self._agent_turn(ctx, msg, state, client, company_ctx, text)

    def _drop_pending(self, state, text) -> OutboundMessage:
        state["pending"] = None
        state["history"] += [{"role": "user", "content": "No, no lo confirmo."}, {"role": "assistant", "content": text}]
        return OutboundMessage(text)

    def _greeting_menu(self, company_ctx) -> OutboundMessage:
        name = company_ctx["company"]["name"]
        return OutboundMessage(
            f"¡Hola! 👋 Soy la asistente de *{name}*. ¿En qué te puedo ayudar?", buttons=MENU_BUTTONS
        )

    async def _menu(self, ctx, msg, state, client, item) -> list[OutboundMessage]:
        if item == "services":
            return [OutboundMessage(fmt.services_text(await self.core.services(ctx.company_id)))]
        if item == "bookings":
            return [OutboundMessage(fmt.bookings_text(await self.core.client_bookings(ctx.company_id, client["id"])))]
        if item == "human":
            await self._handoff(ctx, msg, state, client, "La clienta pidió hablar con una persona.")
            return [OutboundMessage("Listo 🙌 Le avisé al equipo; una persona te responderá por aquí a la brevedad.")]
        company_ctx = await self._company_context(ctx.company_id)
        return [self._greeting_menu(company_ctx)]

    async def _handoff(self, ctx, msg, state, client, summary):
        transcript = [
            {"role": m["role"], "text": m["content"]}
            for m in state["history"]
            if m["role"] in ("user", "assistant") and m.get("content")
        ][-20:]
        await self.core.create_handoff(
            ctx.company_id,
            {
                "channel": ctx.channel,
                "external_user_id": msg.user_id,
                "client_id": client["id"],
                "summary": summary,
                "transcript": transcript,
            },
        )

    # ------------------------------------------------------------------ reminder quick replies
    async def _reminder_reply(self, ctx, msg, state, client, company_ctx, button) -> list[OutboundMessage]:
        """Buttons of the WhatsApp reminder template: rem:<confirm|reschedule|cancel>:<booking code>."""
        try:
            _, action, code = button.split(":", 2)
        except ValueError:
            return [OutboundMessage("No reconozco esa opción 🙈", buttons=MENU_BUTTONS)]
        state["history"].append({"role": "user", "content": msg.text or f"[botón recordatorio: {action} {code}]"})
        if action == "confirm":
            try:
                b = await self.core.confirm_attendance(ctx.company_id, code, client["id"])
            except CoreError:
                text = "No encontré una reserva activa con ese código. ¿Te ayudo con algo más?"
            else:
                name = (client.get("full_name") or "").split(" ")[0]
                text = (
                    f"¡Gracias{', ' + name if name else ''}! 💖 Te esperamos el {b['label']} en {b['branch']['name']}."
                )
            state["history"].append({"role": "assistant", "content": text})
            return [OutboundMessage(text)]
        if action == "cancel":
            tctx = self._tool_context(ctx, msg, state, client, company_ctx)
            from .tools import propose_cancellation

            try:
                await propose_cancellation(tctx, booking_code=code, reason="cancelada desde el recordatorio")
            except CoreError:
                text = "No encontré una reserva activa con ese código."
                state["history"].append({"role": "assistant", "content": text})
                return [OutboundMessage(text)]
            pending = state["pending"]
            state["history"].append({"role": "assistant", "content": pending["summary"]})
            return [OutboundMessage(pending["summary"], buttons=self._confirm_buttons(pending["token"]))]
        # reschedule
        if self.llm is None:
            text = "Para cambiar la hora te conecto con el equipo 🙌"
            await self._handoff(ctx, msg, state, client, f"La clienta quiere reprogramar la reserva {code}.")
            state["history"].append({"role": "assistant", "content": text})
            return [OutboundMessage(text)]
        state["history"].pop()  # the agent turn records the user message itself
        return await self._agent_turn(
            ctx, msg, state, client, company_ctx, f"Quiero cambiar la hora de mi reserva {code}. ¿Qué horarios hay?"
        )

    def _tool_context(self, ctx, msg, state, client, company_ctx, text: str = "") -> ToolContext:
        return ToolContext(
            core=self.core,
            company_id=ctx.company_id,
            channel=ctx.channel,
            user_id=msg.user_id,
            client=client,
            context=company_ctx,
            state=state,
            pending_ttl_seconds=self.s.pending_action_ttl_minutes * 60,
            transcript=[
                {"role": m["role"], "text": m["content"]}
                for m in state["history"]
                if m["role"] in ("user", "assistant") and m.get("content")
            ]
            + ([{"role": "user", "text": text}] if text else []),
        )

    # ------------------------------------------------------------------ AI turn
    async def _agent_turn(self, ctx, msg, state, client, company_ctx, text) -> list[OutboundMessage]:
        tz = ZoneInfo(company_ctx["company"]["timezone"])
        system = build_system_prompt(company_ctx, client, ctx.channel, now=datetime.now(tz))
        tctx = self._tool_context(ctx, msg, state, client, company_ctx, text)
        history_backup = list(state["history"])
        try:
            result = await run_agent(self.llm, system, state["history"], text, tctx, self.s.llm_max_tool_rounds)
        except LLMUnavailable as exc:
            log.warning("llm_unavailable", error=str(exc))
            state["history"] = history_backup
            return [
                OutboundMessage(
                    "Estoy con problemas para procesar mensajes libres en este momento 🙏 "
                    "Puedes usar estas opciones:",
                    buttons=MENU_BUTTONS,
                )
            ]
        if result.handoff:
            return [OutboundMessage(result.text or "Listo 🙌 Le avisé al equipo; una persona te responderá por aquí.")]
        if result.proposed and state.get("pending"):
            pending = state["pending"]
            lead = f"{result.text}\n\n" if result.text else ""
            return [OutboundMessage(lead + pending["summary"], buttons=self._confirm_buttons(pending["token"]))]
        return [OutboundMessage(result.text or "¿En qué más te puedo ayudar?")]

    # ------------------------------------------------------------------ confirmed actions
    async def _execute_pending(self, ctx, state, client, company_ctx) -> OutboundMessage:
        pending = state["pending"]
        state["pending"] = None
        kind, payload = pending["kind"], dict(pending["payload"])
        try:
            if kind == "create":
                payload["idempotency_key"] = f"bot-{pending['token']}"  # double taps never double-book
                booking = await self.core.create_booking(ctx.company_id, payload)
                text = fmt.booking_confirmed(booking, company_ctx["company"]["require_client_email"])
            elif kind == "reschedule":
                code = payload.pop("code")
                text = fmt.rescheduled(await self.core.reschedule(ctx.company_id, code, payload))
            elif kind == "cancel":
                code = payload.pop("code")
                text = fmt.cancelled(await self.core.cancel(ctx.company_id, code, payload))
            else:  # pragma: no cover
                text = "No reconozco esa acción."
        except CoreError as e:
            log.info("pending_action_rejected", kind=kind, code=e.code)
            text = f"No pude completarlo: {e.message}."
            alts = (e.details or {}).get("alternatives") if isinstance(e.details, dict) else None
            if alts:
                text += (
                    " Otros horarios cercanos: " + ", ".join(a.get("label") or a["starts_at"] for a in alts[:4]) + "."
                )
        # Keep strict user/assistant alternation (some chat templates require it).
        state["history"] += [{"role": "user", "content": "Sí, confirmo."}, {"role": "assistant", "content": text}]
        return OutboundMessage(text)
