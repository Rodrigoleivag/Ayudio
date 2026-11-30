"""Typed client for core-service's internal API. All tenant/client identifiers are supplied by
bot-service from the verified channel — never by the LLM."""

from typing import Any

import httpx

from .config import get_settings


class CoreError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


class CoreClient:
    def __init__(
        self, base_url: str | None = None, api_key: str | None = None, transport: httpx.AsyncBaseTransport | None = None
    ):
        s = get_settings()
        self._http = httpx.AsyncClient(
            base_url=base_url or s.core_url,
            headers={"X-Internal-Api-Key": api_key or s.internal_api_key},
            timeout=httpx.Timeout(20.0, connect=5.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _req(self, method: str, url: str, **kw) -> Any:
        r = await self._http.request(method, url, **kw)
        if r.status_code >= 400:
            try:
                body = r.json()
            except ValueError:
                body = {}
            if isinstance(body.get("detail"), str):
                raise CoreError(r.status_code, "http_error", body["detail"])
            raise CoreError(
                r.status_code, body.get("error", "http_error"), body.get("message") or r.text[:300], body.get("details")
            )
        return r.json() if r.content else None

    # routing / context
    async def resolve_channel(self, channel: str, *, external_id: str | None = None, company_slug: str | None = None):
        params = {
            "channel": channel,
            **({"external_id": external_id} if external_id else {}),
            **({"company_slug": company_slug} if company_slug else {}),
        }
        return await self._req("GET", "/internal/channels/resolve", params=params)

    async def context(self, company_id: str):
        return await self._req("GET", f"/internal/companies/{company_id}/context")

    # catalog
    async def services(self, company_id: str, branch_id: str | None = None, category: str | None = None):
        params = {k: v for k, v in {"branch_id": branch_id, "category": category}.items() if v}
        return await self._req("GET", f"/internal/companies/{company_id}/services", params=params)

    async def availability(self, company_id: str, **params):
        params = {k: v for k, v in params.items() if v is not None}
        return await self._req("GET", f"/internal/companies/{company_id}/availability", params=params)

    async def faqs(self, company_id: str):
        return await self._req("GET", f"/internal/companies/{company_id}/faqs")

    async def knowledge_search(self, company_id: str, query: str, top_k: int = 5, branch_id: str | None = None):
        body = {"query": query, "top_k": top_k, **({"branch_id": branch_id} if branch_id else {})}
        return await self._req("POST", f"/internal/companies/{company_id}/knowledge/search", json=body)

    # clients
    async def identify(
        self, company_id: str, channel: str, external_id: str, display_name: str | None = None, phone: str | None = None
    ):
        return await self._req(
            "POST",
            f"/internal/companies/{company_id}/clients/identify",
            json={"channel": channel, "external_id": external_id, "display_name": display_name, "phone": phone},
        )

    async def update_profile(self, company_id: str, client_id: str, **fields):
        return await self._req(
            "PATCH",
            f"/internal/companies/{company_id}/clients/{client_id}",
            json={k: v for k, v in fields.items() if v},
        )

    async def client_bookings(self, company_id: str, client_id: str):
        return await self._req("GET", f"/internal/companies/{company_id}/clients/{client_id}/bookings")

    # bookings
    async def validate_booking(self, company_id: str, body: dict):
        return await self._req("POST", f"/internal/companies/{company_id}/bookings/validate", json=body)

    async def create_booking(self, company_id: str, body: dict):
        return await self._req("POST", f"/internal/companies/{company_id}/bookings", json=body)

    async def get_booking(self, company_id: str, code: str, client_id: str):
        return await self._req(
            "GET", f"/internal/companies/{company_id}/bookings/{code}", params={"client_id": client_id}
        )

    async def reschedule(self, company_id: str, code: str, body: dict):
        return await self._req("POST", f"/internal/companies/{company_id}/bookings/{code}/reschedule", json=body)

    async def cancel(self, company_id: str, code: str, body: dict):
        return await self._req("POST", f"/internal/companies/{company_id}/bookings/{code}/cancel", json=body)

    async def confirm_attendance(self, company_id: str, code: str, client_id: str):
        return await self._req(
            "POST",
            f"/internal/companies/{company_id}/bookings/{code}/confirm-attendance",
            json={"client_id": client_id},
        )

    # human handoff
    async def create_handoff(self, company_id: str, body: dict):
        return await self._req("POST", f"/internal/companies/{company_id}/handoffs", json=body)

    async def active_handoff(self, company_id: str, channel: str, external_user_id: str):
        return await self._req(
            "GET",
            f"/internal/companies/{company_id}/handoffs/active",
            params={"channel": channel, "external_user_id": external_user_id},
        )

    async def append_handoff_message(self, company_id: str, handoff_id: str, text: str):
        return await self._req(
            "POST",
            f"/internal/companies/{company_id}/handoffs/{handoff_id}/messages",
            json={"direction": "in", "text": text},
        )
