"""Admin: company settings, branches & hours, admin users, messaging channels."""

import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..models import Branch, BranchHours, Channel, ChannelConfig, User, UserRole
from ..schemas.admin import (
    BranchCreate,
    BranchUpdate,
    CalendarCredentialsIn,
    ChannelUpdate,
    CompanyUpdate,
    TestReminderIn,
    UserCreate,
    UserOut,
    UserUpdate,
)
from ..schemas.common import TimeRange
from ..security import decrypt_secrets, encrypt_secrets, hash_password, random_token
from ..services import messaging
from .common import catalog_changed, get_branch
from .deps import AdminContext, get_admin_context
from .serializers import REQUIRED_CREDENTIALS, branch_out, channel_out, company_out

router = APIRouter(prefix="/admin", tags=["admin: organisation"])


# ---------------------------------------------------------------- company
@router.get("/company")
async def get_company(ctx: AdminContext = Depends(get_admin_context)):
    return company_out(ctx.company)


@router.patch("/company")
async def update_company(
    data: CompanyUpdate, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(ctx.company, k, v)
    await catalog_changed(session, ctx.company.id)
    return company_out(ctx.company)


@router.put("/company/calendar-credentials", status_code=204)
async def set_calendar_credentials(data: CalendarCredentialsIn, ctx: AdminContext = Depends(get_admin_context)):
    ctx.ensure_company_admin()
    if data.type == "service_account" and not data.info:
        raise HTTPException(422, "service_account requires 'info'")
    if data.type == "oauth" and not (data.refresh_token and data.client_id and data.client_secret):
        raise HTTPException(422, "oauth requires refresh_token, client_id and client_secret")
    ctx.company.calendar_credentials_encrypted = encrypt_secrets(data.model_dump(exclude_none=True))


@router.delete("/company/calendar-credentials", status_code=204)
async def delete_calendar_credentials(ctx: AdminContext = Depends(get_admin_context)):
    ctx.ensure_company_admin()
    ctx.company.calendar_credentials_encrypted = None


# ---------------------------------------------------------------- branches
@router.get("/branches")
async def list_branches(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    stmt = select(Branch).where(Branch.company_id == ctx.company.id).order_by(Branch.name)
    if ctx.branch_scope:
        stmt = stmt.where(Branch.id == ctx.branch_scope)
    return [branch_out(b) for b in (await session.execute(stmt)).scalars()]


@router.post("/branches", status_code=201)
async def create_branch(
    data: BranchCreate, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    branch = Branch(company_id=ctx.company.id, **data.model_dump(exclude={"hours"}))
    branch.hours = [BranchHours(weekday=h.weekday, opens_at=h.start, closes_at=h.end) for h in data.hours]
    try:
        async with session.begin_nested():
            session.add(branch)
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Ya existe una sucursal con ese slug") from exc
    await catalog_changed(session, ctx.company.id)
    return branch_out(branch)


@router.get("/branches/{branch_id}")
async def get_branch_detail(
    branch_id: uuid.UUID, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_branch(branch_id)
    return branch_out(await get_branch(session, ctx.company, branch_id))


@router.patch("/branches/{branch_id}")
async def update_branch(
    branch_id: uuid.UUID,
    data: BranchUpdate,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    ctx.ensure_branch(branch_id)
    branch = await get_branch(session, ctx.company, branch_id)
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(branch, k, v)
    await catalog_changed(session, ctx.company.id)
    return branch_out(branch)


@router.put("/branches/{branch_id}/hours")
async def replace_branch_hours(
    branch_id: uuid.UUID,
    hours: list[TimeRange],
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    ctx.ensure_branch(branch_id)
    branch = await get_branch(session, ctx.company, branch_id)
    branch.hours = [BranchHours(weekday=h.weekday, opens_at=h.start, closes_at=h.end) for h in hours]
    await session.flush()
    await catalog_changed(session, ctx.company.id)
    return branch_out(branch)


# ---------------------------------------------------------------- users
@router.get("/users", response_model=list[UserOut])
async def list_users(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    ctx.ensure_company_admin()
    return (
        (await session.execute(select(User).where(User.company_id == ctx.company.id).order_by(User.email)))
        .scalars()
        .all()
    )


async def _validate_user_branch(session, ctx: AdminContext, role: str, branch_id: uuid.UUID | None):
    if role == UserRole.BRANCH_MANAGER.value:
        if not branch_id:
            raise HTTPException(422, "branch_manager requires branch_id")
        await get_branch(session, ctx.company, branch_id)


@router.post("/users", response_model=UserOut, status_code=201)
async def create_user(
    data: UserCreate, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    ctx.ensure_company_admin()
    await _validate_user_branch(session, ctx, data.role, data.branch_id)
    user = User(
        company_id=ctx.company.id,
        email=data.email.lower(),
        full_name=data.full_name,
        password_hash=hash_password(data.password),
        role=UserRole(data.role),
        branch_id=data.branch_id if data.role == "branch_manager" else None,
    )
    try:
        async with session.begin_nested():
            session.add(user)
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Email ya registrado") from exc
    return user


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    data: UserUpdate,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    ctx.ensure_company_admin()
    user = await session.get(User, user_id)
    if not user or user.company_id != ctx.company.id:
        raise HTTPException(404, "User not found")
    upd = data.model_dump(exclude_unset=True)
    role = upd.get("role", user.role.value)
    branch_id = upd.get("branch_id", user.branch_id)
    await _validate_user_branch(session, ctx, role, branch_id)
    if "password" in upd:
        user.password_hash = hash_password(upd.pop("password"))
    if "role" in upd:
        user.role = UserRole(upd.pop("role"))
    for k, v in upd.items():
        setattr(user, k, v)
    if user.role == UserRole.COMPANY_ADMIN:
        user.branch_id = None
    return user


# ---------------------------------------------------------------- channels
REQUIRED_KEYS = {Channel(k): v for k, v in REQUIRED_CREDENTIALS.items()}


async def _channel(session, ctx: AdminContext, channel: Channel) -> ChannelConfig:
    cfg = (
        await session.execute(
            select(ChannelConfig).where(ChannelConfig.company_id == ctx.company.id, ChannelConfig.channel == channel)
        )
    ).scalar_one_or_none()
    if cfg is None:
        cfg = ChannelConfig(company_id=ctx.company.id, channel=channel, enabled=channel == Channel.WHATSAPP)
        session.add(cfg)
        await session.flush()
    return cfg


@router.get("/channels")
async def list_channels(ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)):
    ctx.ensure_company_admin()
    return [channel_out(await _channel(session, ctx, ch)) for ch in Channel]


@router.put("/channels/{channel}")
async def update_channel(
    channel: Channel,
    data: ChannelUpdate,
    ctx: AdminContext = Depends(get_admin_context),
    session: AsyncSession = Depends(get_db),
):
    ctx.ensure_company_admin()
    cfg = await _channel(session, ctx, channel)
    upd = data.model_dump(exclude_unset=True)
    if "credentials" in upd and upd["credentials"] is not None:
        merged = {**decrypt_secrets(cfg.credentials_encrypted), **upd.pop("credentials")}
        if channel == Channel.TELEGRAM:
            merged.setdefault("webhook_secret", random_token(24))
        cfg.credentials_encrypted = encrypt_secrets(merged)
    upd.pop("credentials", None)
    if "settings" in upd:
        new_settings = upd.pop("settings") or {}
        if channel != Channel.WHATSAPP and new_settings.get("reminder_template"):
            raise HTTPException(422, "Las plantillas de recordatorio solo aplican a WhatsApp")
        cfg.settings = {**(cfg.settings or {}), **{k: v for k, v in new_settings.items() if v is not None}}
    for k, v in upd.items():
        setattr(cfg, k, v)
    if upd.get("enabled") is True or (cfg.enabled and "credentials" in data.model_fields_set):
        # Enabling (or changing credentials of an enabled channel) requires a complete configuration.
        creds = decrypt_secrets(cfg.credentials_encrypted)
        missing = REQUIRED_KEYS[channel] - set(creds)
        if not cfg.external_id:
            missing = missing | {"external_id"}
        if missing:
            raise HTTPException(422, f"Para habilitar {channel.value} faltan: {', '.join(sorted(missing))}")
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Ese identificador de canal ya está asociado a otra empresa") from exc
    await catalog_changed(session, ctx.company.id)  # landing/bot contact links
    return channel_out(cfg)


@router.post("/channels/whatsapp/test-reminder")
async def test_reminder(
    data: TestReminderIn, ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    """Sends the configured reminder template with sample values, to check it before clients get it."""
    ctx.ensure_company_admin()
    cfg = await _channel(session, ctx, Channel.WHATSAPP)
    tpl = (cfg.settings or {}).get("reminder_template")
    if not cfg.enabled or not tpl or not tpl.get("name"):
        raise HTTPException(422, "Habilita WhatsApp y configura la plantilla de recordatorio primero")
    sample = {
        "client_name": "María",
        "service": "Servicio de prueba",
        "datetime": "lunes 1 de enero, 10:00",
        "branch": "Sucursal principal",
        "professional": "Profesional",
        "code": "TEST0000",
    }
    to = "".join(ch for ch in data.to if ch.isdigit())
    try:
        result = await messaging.bot_post(
            "/internal/send-template", messaging.template_payload(ctx.company, to, tpl, sample, "TEST0000")
        )
    except messaging.MessagingError as exc:
        raise HTTPException(502, f"WhatsApp rechazó la plantilla: {exc}") from exc
    return {"ok": True, "result": result}


@router.post("/channels/telegram/register-webhook")
async def register_telegram_webhook(
    ctx: AdminContext = Depends(get_admin_context), session: AsyncSession = Depends(get_db)
):
    """Points the company's Telegram bot to bot-service (webhook mode, secret token verified)."""
    ctx.ensure_company_admin()
    cfg = await _channel(session, ctx, Channel.TELEGRAM)
    creds = decrypt_secrets(cfg.credentials_encrypted)
    if "bot_token" not in creds:
        raise HTTPException(422, "Configura primero el bot_token de Telegram")
    s = get_settings()
    url = f"{s.bot_public_base_url.rstrip('/')}/webhooks/telegram/{ctx.company.slug}"
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            f"{s.telegram_api_base}/bot{creds['bot_token']}/setWebhook",
            json={
                "url": url,
                "secret_token": creds["webhook_secret"],
                "allowed_updates": ["message", "callback_query"],
                "drop_pending_updates": True,
            },
        )
    body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
    if resp.status_code != 200 or not body.get("ok"):
        raise HTTPException(502, f"Telegram rechazó el webhook: {body.get('description', resp.text[:200])}")
    return {"ok": True, "url": url}
