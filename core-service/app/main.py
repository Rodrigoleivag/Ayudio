"""FastAPI application for the Ayudio core service."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text

from .api import admin_calendar, admin_catalog, admin_knowledge, admin_ops, admin_org, auth, internal, platform, public
from .config import get_settings
from .db import dispose_engine, session_scope
from .logging import configure_logging, get_logger
from .models import User, UserRole
from .security import hash_password
from .services.errors import DomainError

log = get_logger(__name__)


async def bootstrap_platform_admin() -> None:
    s = get_settings()
    if not (s.bootstrap_admin_email and s.bootstrap_admin_password):
        return
    async with session_scope() as session:
        exists = await session.scalar(select(User.id).where(User.role == UserRole.PLATFORM_ADMIN).limit(1))
        if not exists:
            session.add(
                User(
                    email=s.bootstrap_admin_email.lower(),
                    full_name="Platform admin",
                    password_hash=hash_password(s.bootstrap_admin_password),
                    role=UserRole.PLATFORM_ADMIN,
                )
            )
            log.info("platform_admin_bootstrapped", email=s.bootstrap_admin_email)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    await bootstrap_platform_admin()
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Ayudio Core API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if s.environment != "production" else None,
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[*s.cors_origins, s.admin_panel_url.rstrip("/")],
        allow_origin_regex=s.cors_origin_regex,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(DomainError)
    async def domain_error(_: Request, exc: DomainError):
        return JSONResponse(
            status_code=exc.status_code, content={"error": exc.code, "message": exc.message, "details": exc.details}
        )

    @app.get("/health", tags=["ops"])
    async def health():
        return {"status": "ok"}

    @app.get("/ready", tags=["ops"])
    async def ready():
        try:
            async with session_scope() as session:
                await session.execute(text("SELECT 1"))
            return {"status": "ready"}
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(status_code=503, content={"status": "unavailable", "error": str(exc)})

    for r in (
        auth.router,
        platform.router,
        admin_org.router,
        admin_catalog.router,
        admin_ops.router,
        admin_knowledge.router,
        admin_calendar.router,
        admin_calendar.public_router,
        internal.router,
        public.router,
    ):
        app.include_router(r)
    return app


app = create_app()
