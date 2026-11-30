import os

os.environ.update(
    {
        "ENVIRONMENT": "test",
        "LLM_PROVIDER": "mock",
        "REDIS_URL": "",
        "INTERNAL_API_KEY": "ik",
        "WHATSAPP_APP_SECRET": "app-secret",
        "WHATSAPP_VERIFY_TOKEN": "verify-me",
        "LOG_LEVEL": "WARNING",
        # pinned so a developer's shell/.env cannot leak into tests
        "WHATSAPP_GRAPH_BASE": "https://graph.facebook.com/v21.0",
        "TELEGRAM_API_BASE": "https://api.telegram.org",
        "WHATSAPP_ALLOW_UNSIGNED": "false",
        "STT_PROVIDER": "none",
        "TTS_PROVIDER": "none",
        "CORE_URL": "http://core:8000",
        "RATE_LIMIT_MESSAGES": "20",
    }
)

import json  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

import pytest  # noqa: E402

from bot.core_client import CoreError  # noqa: E402
from bot.engine.llm import LLMReply, LLMUnavailable, ToolCall  # noqa: E402

TZ = ZoneInfo("America/Santiago")


def validate_protocol(messages: list[dict]) -> None:
    """Mimics the OpenAI-compatible API validation that rejected the old implementation (HTTP 400)."""
    assert messages[0]["role"] == "system"
    open_calls: set[str] = set()
    for i, m in enumerate(messages[1:], 1):
        if m["role"] == "tool":
            if m["tool_call_id"] not in open_calls:
                raise AssertionError(f"message {i}: tool result without a preceding assistant tool_call")
            open_calls.discard(m["tool_call_id"])
        else:
            if open_calls:
                raise AssertionError(f"message {i}: missing tool results for {open_calls}")
            if m["role"] == "assistant" and m.get("tool_calls"):
                open_calls = {tc["id"] for tc in m["tool_calls"]}
    if open_calls:
        raise AssertionError("conversation ends with unanswered tool calls")
    roles = [m["role"] for m in messages[1:] if m["role"] != "tool"]
    assert roles and roles[0] == "user", "history must start with a user message"


class ScriptedLLM:
    """Each script step is either ("tools", [(name, args), ...]) or ("text", "...")."""

    def __init__(self, steps=None):
        self.steps = list(steps or [])
        self.calls: list[list[dict]] = []
        self.fail = False

    def add(self, *steps):
        self.steps.extend(steps)

    async def complete(self, messages, tools):
        if self.fail:
            raise LLMUnavailable("429 rate limited")
        validate_protocol(messages)
        self.calls.append(json.loads(json.dumps(messages)))
        kind, value = self.steps.pop(0)
        if kind == "tools":
            return LLMReply(
                content=None,
                tool_calls=[
                    ToolCall(id=f"call_{uuid.uuid4().hex[:8]}", name=n, arguments=json.dumps(a)) for n, a in value
                ],
            )
        return LLMReply(content=value)

    def last_tool_results(self) -> list[dict]:
        return [json.loads(m["content"]) for m in self.calls[-1] if m["role"] == "tool"]


def slot_time(day_offset=3, hour=10):
    d = (datetime.now(TZ) + timedelta(days=day_offset)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return d


class FakeCore:
    """In-memory stand-in for core-service's internal API (contract mirrors core_client)."""

    def __init__(self, require_email=True):
        self.company_id = "c1"
        self.client = {"id": "cl-1", "full_name": "María", "email": "maria@x.cl", "phone": "+569", "missing_fields": []}
        self.require_email = require_email
        self.created: list[dict] = []
        self.bookings: dict[str, dict] = {}
        self.owners: dict[str, str] = {}
        self.handoff = None
        self.handoff_messages: list[str] = []
        self.calls: list[tuple] = []

    def _slot(self, hour=10):
        s = slot_time(hour=hour)
        return {
            "starts_at": s.isoformat(),
            "ends_at": (s + timedelta(hours=1)).isoformat(),
            "label": f"lunes {hour}:00",
            "local_time": f"{hour}:00",
            "professional_id": "p1",
            "professional_name": "Carla",
            "branch_id": "b1",
            "branch_name": "Providencia",
        }

    def _booking(self, code, starts_at, status="confirmed"):
        return {
            "id": "bk-" + code,
            "code": code,
            "status": status,
            "label": "lunes 10:00",
            "starts_at": starts_at,
            "price": 35000,
            "price_label": "$35.000",
            "cancellation_fee": 0,
            "service": {"id": "s1", "name": "Masaje Relajante", "duration_minutes": 60},
            "professional": {"id": "p1", "name": "Carla"},
            "branch": {"id": "b1", "name": "Providencia", "address": "Av. Providencia 1234"},
            "client": dict(self.client),
        }

    async def resolve_channel(self, channel, external_id=None, company_slug=None):
        raise CoreError(404, "not_found", "nope")

    async def context(self, company_id):
        return {
            "company": {
                "id": "c1",
                "name": "Bella Estética",
                "timezone": "America/Santiago",
                "bot_persona": None,
                "require_client_email": self.require_email,
            },
            "policies": {
                "cancel_min_hours": 24,
                "late_cancel_fee_pct": 50,
                "min_booking_notice_minutes": 60,
                "booking_horizon_days": 60,
                "max_active_bookings_per_client": 3,
            },
            "branches": [
                {
                    "id": "b1",
                    "name": "Providencia",
                    "address": "Av. Providencia 1234",
                    "hours": "lunes 09:00-19:00",
                    "directions": None,
                }
            ],
            "channels": {},
        }

    async def identify(self, company_id, channel, external_id, display_name=None, phone=None):
        self.calls.append(("identify", channel, external_id))
        return {"client": dict(self.client), "created": False}

    async def update_profile(self, company_id, client_id, **fields):
        self.client.update({k: v for k, v in fields.items() if v})
        self.client["missing_fields"] = [f for f in ("full_name", "email") if not self.client.get(f)]
        return dict(self.client)

    async def services(self, company_id, branch_id=None, category=None):
        return [
            {
                "id": "s1",
                "name": "Masaje Relajante",
                "category": "Masajes",
                "duration_minutes": 60,
                "price": 35000,
                "price_label": "$35.000",
                "description": "Relajante",
                "professionals": [
                    {"id": "p1", "name": "Carla", "branch_name": "Providencia", "price_label": "$35.000"}
                ],
            }
        ]

    async def availability(self, company_id, **params):
        self.calls.append(("availability", params))
        return {"slots": [self._slot(10), self._slot(11)], "truncated": False}

    async def knowledge_search(self, company_id, query, top_k=5, branch_id=None):
        return {"results": [{"content": "El masaje relajante usa aromaterapia.", "title": "Guía de servicios"}]}

    async def client_bookings(self, company_id, client_id):
        return [b for b in self.bookings.values() if b["status"] == "confirmed"]

    async def validate_booking(self, company_id, body):
        if self.require_email and not self.client.get("email"):
            raise CoreError(400, "client_profile_incomplete", "Falta el email del cliente", {"missing": ["email"]})
        assert body["client_id"] == self.client["id"]
        return self._booking("PREVIEW", body["starts_at"])

    async def create_booking(self, company_id, body):
        self.calls.append(("create_booking", body))
        for b in self.created:
            if b["idempotency_key"] == body["idempotency_key"]:
                return self.bookings[b["code"]]
        code = f"ABC{len(self.created) + 1:05d}"
        self.created.append({**body, "code": code})
        self.bookings[code] = self._booking(code, body["starts_at"])
        self.owners[code] = body["client_id"]
        return self.bookings[code]

    async def get_booking(self, company_id, code, client_id):
        b = self.bookings.get(code.upper())
        if not b or self.owners.get(code.upper()) != client_id:
            raise CoreError(404, "booking_not_found", "Reserva no encontrada")
        return b

    async def reschedule(self, company_id, code, body):
        self.calls.append(("reschedule", code, body))
        b = dict(self.bookings[code], starts_at=body["starts_at"], label="martes 16:00")
        if not body.get("dry_run"):
            self.bookings[code] = b
        return b

    async def cancel(self, company_id, code, body):
        self.calls.append(("cancel", code, body))
        self.bookings[code]["status"] = "cancelled"
        return self.bookings[code]

    async def confirm_attendance(self, company_id, code, client_id):
        b = await self.get_booking(company_id, code, client_id)
        if b["status"] != "confirmed":
            raise CoreError(409, "http_error", "La reserva ya no está activa")
        b["client_confirmed_at"] = "now"
        return b

    async def create_handoff(self, company_id, body):
        self.handoff = {"id": "h1", **body}
        return {"id": "h1", "status": "open"}

    async def active_handoff(self, company_id, channel, external_user_id):
        return {"active": self.handoff is not None, "id": "h1" if self.handoff else None}

    async def append_handoff_message(self, company_id, handoff_id, text):
        self.handoff_messages.append(text)


@pytest.fixture
def core():
    return FakeCore()


@pytest.fixture
def llm():
    return ScriptedLLM()
