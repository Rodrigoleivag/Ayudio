"""Agent tools. Company and client identity are injected from the verified channel (ToolContext);
the model can only pass business arguments. Mutations are never executed by a tool: `propose_*`
stores a pending action that runs only after the user explicitly confirms."""

import json
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..core_client import CoreClient, CoreError
from .format import booking_summary, cancellation_summary, reschedule_summary


def _fn(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
                "additionalProperties": False,
            },
        },
    }


TOOL_SPECS = [
    _fn(
        "list_services",
        "Lista los servicios reservables con duración, precio vigente y profesionales.",
        {
            "category": {"type": "string", "description": "Filtro opcional por categoría, ej. 'uñas'"},
            "branch_id": {"type": "string", "description": "Filtro opcional por sucursal"},
        },
    ),
    _fn(
        "check_availability",
        "Horarios libres reales para un servicio. Devuelve starts_at exactos para proponer.",
        {
            "service_id": {"type": "string"},
            "date": {"type": "string", "description": "Día a consultar, YYYY-MM-DD"},
            "date_to": {"type": "string", "description": "Fin de rango opcional, YYYY-MM-DD (máx 14 días)"},
            "time_from": {"type": "string", "description": "Hora mínima HH:MM (ej. 'en la tarde' = 14:00)"},
            "time_to": {"type": "string", "description": "Hora máxima HH:MM"},
            "professional_id": {"type": "string"},
            "branch_id": {"type": "string"},
        },
        ["service_id", "date"],
    ),
    _fn(
        "search_knowledge",
        "Busca en la base de conocimiento de la empresa (descripciones, cuidados, preparación, políticas, FAQ).",
        {"query": {"type": "string"}},
        ["query"],
    ),
    _fn("get_my_bookings", "Reservas futuras confirmadas de esta clienta (con su código).", {}),
    _fn(
        "update_my_profile",
        "Guarda nombre, email o teléfono de la clienta cuando los entregue.",
        {"full_name": {"type": "string"}, "email": {"type": "string"}, "phone": {"type": "string"}},
    ),
    _fn(
        "propose_booking",
        "Prepara una reserva para que la clienta la confirme. Requiere un starts_at de check_availability.",
        {
            "service_id": {"type": "string"},
            "starts_at": {"type": "string", "description": "ISO 8601 exacto de check_availability"},
            "professional_id": {"type": "string"},
            "branch_id": {"type": "string"},
        },
        ["service_id", "starts_at"],
    ),
    _fn(
        "propose_reschedule",
        "Prepara el cambio de hora de una reserva existente para que la clienta lo confirme.",
        {
            "booking_code": {"type": "string"},
            "new_starts_at": {"type": "string", "description": "ISO 8601 de check_availability"},
            "professional_id": {"type": "string"},
        },
        ["booking_code", "new_starts_at"],
    ),
    _fn(
        "propose_cancellation",
        "Prepara la cancelación de una reserva para que la clienta la confirme.",
        {"booking_code": {"type": "string"}, "reason": {"type": "string"}},
        ["booking_code"],
    ),
    _fn(
        "request_human",
        "Deriva la conversación a una persona del equipo.",
        {"summary": {"type": "string", "description": "Resumen breve de lo que necesita la clienta"}},
        ["summary"],
    ),
]


@dataclass
class ToolContext:
    core: CoreClient
    company_id: str
    channel: str
    user_id: str
    client: dict
    context: dict
    state: dict
    pending_ttl_seconds: int
    transcript: list[dict] = field(default_factory=list)
    handoff_requested: bool = False
    proposed: bool = False


def _err(e: CoreError) -> dict:
    out = {"error": e.code, "message": e.message}
    if isinstance(e.details, dict):
        if e.details.get("alternatives"):
            out["alternatives"] = [
                {k: a[k] for k in ("starts_at", "professional_id", "professional_name") if k in a}
                for a in e.details["alternatives"][:5]
            ]
        if e.details.get("missing"):
            out["missing"] = e.details["missing"]
    return out


def _set_pending(ctx: ToolContext, kind: str, payload: dict, summary: str) -> dict:
    token = secrets.token_urlsafe(9)
    ctx.state["pending"] = {
        "kind": kind,
        "token": token,
        "payload": payload,
        "summary": summary,
        "expires_at": time.time() + ctx.pending_ttl_seconds,
    }
    ctx.proposed = True
    return {"status": "awaiting_user_confirmation", "summary": summary}


async def run_tool(ctx: ToolContext, name: str, raw_args: str) -> dict[str, Any]:
    try:
        args = json.loads(raw_args or "{}")
        if not isinstance(args, dict):
            raise ValueError
    except ValueError:
        return {"error": "invalid_arguments", "message": "Los argumentos deben ser un objeto JSON válido"}
    fn = _TOOLS.get(name)
    if fn is None:
        return {"error": "unknown_tool", "message": f"No existe la herramienta {name}"}
    try:
        return await fn(ctx, **{k: v for k, v in args.items() if v not in (None, "")})
    except CoreError as e:
        return _err(e)
    except TypeError as e:
        return {"error": "invalid_arguments", "message": str(e)}


async def list_services(ctx: ToolContext, category: str | None = None, branch_id: str | None = None):
    items = await ctx.core.services(ctx.company_id, branch_id=branch_id, category=category)
    return {
        "services": [
            {
                "service_id": s["id"],
                "name": s["name"],
                "category": s["category"],
                "duration_minutes": s["duration_minutes"],
                "price": s["price_label"],
                "description": (s.get("description") or "")[:200],
                "professionals": [
                    {
                        "professional_id": p["id"],
                        "name": p["name"],
                        "branch": p["branch_name"],
                        "price": p["price_label"],
                    }
                    for p in s["professionals"]
                ],
            }
            for s in items
        ]
    }


async def check_availability(
    ctx: ToolContext,
    service_id: str,
    date: str,
    date_to: str | None = None,
    time_from: str | None = None,
    time_to: str | None = None,
    professional_id: str | None = None,
    branch_id: str | None = None,
):
    params = dict(
        service_id=service_id,
        date_from=date,
        date_to=date_to,
        after=time_from,
        before=time_to,
        professional_id=professional_id,
        branch_id=branch_id,
        limit=8,
    )
    data = await ctx.core.availability(ctx.company_id, **params)
    note = None
    if not data["slots"] and not date_to:  # nothing that day: look ahead a week
        from datetime import date as _d
        from datetime import timedelta

        start = _d.fromisoformat(date) + timedelta(days=1)
        params.update(date_from=start.isoformat(), date_to=(start + timedelta(days=6)).isoformat())
        data = await ctx.core.availability(ctx.company_id, **params)
        note = f"Sin horarios el {date}; estos son los siguientes disponibles."
    slots = [
        {
            "starts_at": s["starts_at"],
            "label": s["label"],
            "professional_id": s["professional_id"],
            "professional_name": s["professional_name"],
            "branch_id": s["branch_id"],
            "branch_name": s["branch_name"],
        }
        for s in data["slots"]
    ]
    return {
        "slots": slots,
        **({"note": note} if note else {}),
        **({} if slots else {"message": "No hay horarios disponibles en ese rango."}),
    }


async def search_knowledge(ctx: ToolContext, query: str):
    data = await ctx.core.knowledge_search(ctx.company_id, query, top_k=4)
    return {
        "results": [{"text": r["content"][:1200], "source": r.get("title") or r.get("source")} for r in data["results"]]
    }


async def get_my_bookings(ctx: ToolContext):
    rows = await ctx.core.client_bookings(ctx.company_id, ctx.client["id"])
    return {
        "bookings": [
            {
                "code": b["code"],
                "when": b["label"],
                "service": b["service"]["name"],
                "professional": b["professional"]["name"],
                "branch": b["branch"]["name"],
                "price": b["price_label"],
            }
            for b in rows
        ]
    }


async def update_my_profile(
    ctx: ToolContext, full_name: str | None = None, email: str | None = None, phone: str | None = None
):
    updated = await ctx.core.update_profile(
        ctx.company_id, ctx.client["id"], full_name=full_name, email=email, phone=phone
    )
    ctx.client.update(updated)
    return {"saved": True, "missing_fields": updated["missing_fields"]}


def _parse_iso(value: str) -> str:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise CoreError(
            400, "naive_datetime", "Usa el starts_at exacto entregado por check_availability (incluye zona horaria)"
        )
    return dt.isoformat()


async def propose_booking(
    ctx: ToolContext, service_id: str, starts_at: str, professional_id: str | None = None, branch_id: str | None = None
):
    body = {
        "client_id": ctx.client["id"],
        "service_id": service_id,
        "starts_at": _parse_iso(starts_at),
        "professional_id": professional_id,
        "branch_id": branch_id,
        "channel": ctx.channel,
    }
    preview = await ctx.core.validate_booking(ctx.company_id, {k: v for k, v in body.items() if v})
    return _set_pending(ctx, "create", {k: v for k, v in body.items() if v}, booking_summary(preview))


async def propose_reschedule(
    ctx: ToolContext, booking_code: str, new_starts_at: str, professional_id: str | None = None
):
    current = await ctx.core.get_booking(ctx.company_id, booking_code, ctx.client["id"])
    body = {
        "client_id": ctx.client["id"],
        "starts_at": _parse_iso(new_starts_at),
        **({"professional_id": professional_id} if professional_id else {}),
    }
    preview = await ctx.core.reschedule(ctx.company_id, current["code"], {**body, "dry_run": True})
    return _set_pending(ctx, "reschedule", {"code": current["code"], **body}, reschedule_summary(current, preview))


async def propose_cancellation(ctx: ToolContext, booking_code: str, reason: str | None = None):
    current = await ctx.core.get_booking(ctx.company_id, booking_code, ctx.client["id"])
    policies = ctx.context["policies"]
    hours_left = (datetime.fromisoformat(current["starts_at"]) - datetime.now().astimezone()).total_seconds() / 3600
    fee = current["price"] * policies["late_cancel_fee_pct"] // 100 if hours_left < policies["cancel_min_hours"] else 0
    body = {"client_id": ctx.client["id"], **({"reason": reason} if reason else {})}
    return _set_pending(ctx, "cancel", {"code": current["code"], **body}, cancellation_summary(current, fee, policies))


async def request_human(ctx: ToolContext, summary: str):
    ctx.handoff_requested = True
    res = await ctx.core.create_handoff(
        ctx.company_id,
        {
            "channel": ctx.channel,
            "external_user_id": ctx.user_id,
            "client_id": ctx.client["id"],
            "summary": summary[:4000],
            "transcript": ctx.transcript[-20:],
        },
    )
    return {"status": "handoff_created" if res.get("status") == "open" else res.get("status")}


_TOOLS = {
    "list_services": list_services,
    "check_availability": check_availability,
    "search_knowledge": search_knowledge,
    "get_my_bookings": get_my_bookings,
    "update_my_profile": update_my_profile,
    "propose_booking": propose_booking,
    "propose_reschedule": propose_reschedule,
    "propose_cancellation": propose_cancellation,
    "request_human": request_human,
}
