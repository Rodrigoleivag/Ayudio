"""Google Calendar connection (OAuth) and busy-time import controls."""

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..jobs.queue import enqueue
from ..logging import get_logger
from ..models import Company, Professional, User, UserRole
from ..security import decrypt_secrets, encrypt_secrets
from ..services import calendar as calendar_mod
from .deps import AdminContext, get_admin_context

log = get_logger(__name__)
router = APIRouter(prefix="/admin/calendar", tags=["admin: google calendar"])
public_router = APIRouter(tags=["google calendar oauth"])

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - public endpoint URL
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
OAUTH_SCOPES = ["openid", "email", *calendar_mod.SCOPES]
STATE_PURPOSE = "gcal-connect"


def _oauth_configured() -> bool:
    s = get_settings()
    return bool(s.google_oauth_client_id and s.google_oauth_client_secret)


@router.get("/status")
async def status(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    creds = (
        decrypt_secrets(ctx.company.calendar_credentials_encrypted)
        if ctx.company.calendar_credentials_encrypted
        else {}
    )
    pros = (
        await session.execute(
            select(Professional)
            .where(Professional.company_id == ctx.company.id, Professional.active.is_(True))
            .order_by(Professional.full_name)
        )
    ).scalars()
    return {
        "sync_enabled": get_settings().calendar_backend == "google",
        "oauth_available": _oauth_configured(),
        "connected": bool(creds),
        "credential_type": creds.get("type"),
        "account_email": creds.get("account_email") or creds.get("subject"),
        "connected_at": creds.get("connected_at"),
        "professionals": [
            {
                "id": p.id,
                "full_name": p.full_name,
                "google_calendar_id": p.google_calendar_id,
                "synced_at": p.calendar_synced_at,
                "sync_error": p.calendar_sync_error,
            }
            for p in pros
        ],
    }


@router.get("/oauth/start")
async def oauth_start(ctx: AdminContext = Depends(get_admin_context)):
    """Returns the Google consent URL. The signed `state` binds the callback to this company and user."""
    ctx.ensure_company_admin()
    if not _oauth_configured():
        raise HTTPException(409, "La plataforma no tiene configurado el cliente OAuth de Google")
    s = get_settings()
    state = jwt.encode(
        {
            "purpose": STATE_PURPOSE,
            "company_id": str(ctx.company.id),
            "user_id": str(ctx.user.id),
            "exp": datetime.now(UTC) + timedelta(minutes=10),
        },
        s.jwt_secret,
        algorithm="HS256",
    )
    params = {
        "client_id": s.google_oauth_client_id,
        "redirect_uri": s.google_oauth_redirect_uri,
        "response_type": "code",
        "scope": " ".join(OAUTH_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return {"authorization_url": f"{AUTH_URL}?{urlencode(params)}"}


def _back_to_panel(**params) -> RedirectResponse:
    return RedirectResponse(
        f"{get_settings().admin_panel_url.rstrip('/')}/settings/calendar?{urlencode(params)}", status_code=302
    )


@public_router.get("/calendar/oauth/callback", include_in_schema=False)
async def oauth_callback(
    state: str, code: str | None = None, error: str | None = None, session: AsyncSession = Depends(get_db)
):
    s = get_settings()
    try:
        claims = jwt.decode(state, s.jwt_secret, algorithms=["HS256"])
        if claims.get("purpose") != STATE_PURPOSE:
            raise jwt.InvalidTokenError("wrong purpose")
    except jwt.PyJWTError:
        return _back_to_panel(calendar="error", reason="invalid_state")
    if error or not code:
        return _back_to_panel(calendar="error", reason=error or "no_code")
    company = await session.get(Company, uuid.UUID(claims["company_id"]))
    user = await session.get(User, uuid.UUID(claims["user_id"]))
    if (
        not company
        or not user
        or not user.active
        or (user.role != UserRole.PLATFORM_ADMIN and user.company_id != company.id)
    ):
        return _back_to_panel(calendar="error", reason="forbidden")

    async with httpx.AsyncClient(timeout=20) as http:
        tok = await http.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": s.google_oauth_client_id,
                "client_secret": s.google_oauth_client_secret,
                "redirect_uri": s.google_oauth_redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if tok.status_code != 200:
            log.warning("google_token_exchange_failed", status=tok.status_code, body=tok.text[:200])
            return _back_to_panel(calendar="error", reason="token_exchange")
        tokens = tok.json()
        if not tokens.get("refresh_token"):
            return _back_to_panel(calendar="error", reason="no_refresh_token")
        email = None
        info = await http.get(USERINFO_URL, headers={"Authorization": f"Bearer {tokens['access_token']}"})
        if info.status_code == 200:
            email = info.json().get("email")
    company.calendar_credentials_encrypted = encrypt_secrets(
        {
            "type": "oauth",
            "refresh_token": tokens["refresh_token"],
            "client_id": s.google_oauth_client_id,
            "client_secret": s.google_oauth_client_secret,
            "account_email": email,
            "scopes": tokens.get("scope", ""),
            "connected_at": datetime.now(UTC).isoformat(),
        }
    )
    await enqueue(
        session,
        "calendar.pull_busy",
        {"company_id": str(company.id)},
        company_id=company.id,
        dedupe_key=f"calendar.pull_busy:{company.id}",
    )
    log.info("google_calendar_connected", company=company.slug, account=email)
    return _back_to_panel(calendar="connected")


@router.get("/calendars")
async def calendars(ctx: AdminContext = Depends(get_admin_context)):
    """Calendars the connected account can write to (to assign one to each professional)."""
    if not ctx.company.calendar_credentials_encrypted:
        raise HTTPException(409, "Google Calendar no está conectado")
    try:
        client = calendar_mod.GoogleCalendar(ctx.company)
        return await client.list_calendars()
    except Exception as exc:  # noqa: BLE001 - revoked token, network...
        raise HTTPException(502, f"No se pudo consultar Google Calendar: {exc}") from exc


@router.post("/sync", status_code=202)
async def sync_now(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    if not ctx.company.calendar_credentials_encrypted:
        raise HTTPException(409, "Google Calendar no está conectado")
    await enqueue(
        session,
        "calendar.pull_busy",
        {"company_id": str(ctx.company.id)},
        company_id=ctx.company.id,
        dedupe_key=f"calendar.pull_busy:{ctx.company.id}",
    )
    return {"status": "queued"}


@router.delete("", status_code=204)
async def disconnect(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    """Stop syncing: removes credentials and the imported busy blocks."""
    from sqlalchemy import delete

    from ..models import ScheduleException

    ctx.ensure_company_admin()
    ctx.company.calendar_credentials_encrypted = None
    await session.execute(
        delete(ScheduleException).where(
            ScheduleException.company_id == ctx.company.id, ScheduleException.source == "google"
        )
    )
