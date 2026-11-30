"""Outbound messaging through bot-service (which owns the WhatsApp/Telegram adapters)."""

import httpx

from ..config import get_settings
from ..models import Booking, Company
from .availability import branch_tz
from .timeutil import format_local


class MessagingError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"bot-service HTTP {status}: {detail}")
        self.status = status


async def bot_post(path: str, payload: dict) -> dict:
    s = get_settings()
    async with httpx.AsyncClient(timeout=20) as http:
        r = await http.post(
            f"{s.bot_internal_url.rstrip('/')}{path}", json=payload, headers={"X-Internal-Api-Key": s.internal_api_key}
        )
    if r.status_code >= 400:
        raise MessagingError(r.status_code, r.text[:300])
    return r.json() if r.content else {}


def reminder_param_values(booking: Booking, company: Company) -> dict[str, str]:
    tz = branch_tz(booking.branch, company)
    first_name = (booking.client.full_name or "").split(" ")[0] or "hola"
    address = f" ({booking.branch.address})" if booking.branch.address else ""
    return {
        "client_name": first_name,
        "service": booking.service.name,
        "datetime": format_local(booking.starts_at, tz),
        "branch": f"{booking.branch.name}{address}",
        "professional": booking.professional.full_name,
        "code": booking.code,
    }


def template_payload(company: Company, to: str, template: dict, values: dict[str, str], code: str) -> dict:
    return {
        "company_slug": company.slug,
        "to": to,
        "template": template["name"],
        "language": template.get("language", "es"),
        "body_params": [values[p] for p in template.get("params", [])],
        # Quick-reply payloads come back in the webhook, so the bot knows which booking and action.
        "button_payloads": [f"rem:{kind}:{code}" for kind in template.get("buttons", [])],
    }
