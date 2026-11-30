"""Test fixtures: real PostgreSQL (+pgvector), schema created by Alembic, tables truncated per test."""

import os
import subprocess
import sys
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://postgres@localhost:5434/ayudio_test")
os.environ.update(
    {
        "DATABASE_URL": TEST_DB,
        "ENVIRONMENT": "test",
        "INTERNAL_API_KEY": "test-internal-key",
        "JWT_SECRET": "test-jwt-secret-with-enough-length-123",
        "SECRETS_ENCRYPTION_KEY": os.environ.get("SECRETS_ENCRYPTION_KEY") or Fernet.generate_key().decode(),
        "EMAIL_BACKEND": "console",
        "CALENDAR_BACKEND": "none",
        "EMBEDDING_PROVIDER": "hash",
        "LOG_FORMAT": "console",
        "LOG_LEVEL": "WARNING",
        # Pin everything that changes behaviour, so a developer's shell/.env cannot leak into tests.
        "BOT_INTERNAL_URL": "http://bot:8000",
        "ADMIN_PANEL_URL": "http://localhost:3001",
        "GOOGLE_OAUTH_CLIENT_ID": "",
        "GOOGLE_OAUTH_CLIENT_SECRET": "",
        "GOOGLE_OAUTH_REDIRECT_URI": "http://localhost:8001/calendar/oauth/callback",
        "OCR_PROVIDER": "tesseract",
        "NVIDIA_API_KEY": "",
        "REMINDER_HOURS_BEFORE": "24",
        "CORS_ORIGIN_REGEX": "",
        "BOOTSTRAP_ADMIN_EMAIL": "",
        "BOOTSTRAP_ADMIN_PASSWORD": "",
    }
)

import httpx  # noqa: E402
import pytest_asyncio as _pa  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
INTERNAL = {"X-Internal-Api-Key": "test-internal-key"}


def pytest_collection_modifyitems(items):
    marker = pytest.mark.asyncio(loop_scope="session")
    for item in items:
        if _pa.is_async_test(item):
            item.add_marker(marker, append=False)


def _admin_url(url: str) -> tuple[str, str]:
    base, dbname = url.rsplit("/", 1)
    return base + "/postgres", dbname


@pytest.fixture(scope="session", autouse=True)
def _database():
    import asyncio

    admin_url, dbname = _admin_url(TEST_DB)

    async def recreate():
        eng = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        async with eng.connect() as c:
            await c.execute(text(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)'))
            await c.execute(
                text(
                    f"CREATE DATABASE \"{dbname}\" ENCODING 'UTF8' LC_COLLATE 'C.UTF-8' LC_CTYPE 'C.UTF-8' TEMPLATE template0"
                )
            )
        await eng.dispose()

    asyncio.run(recreate())
    # The schema is built by the real migration, so every test run also tests the migration.
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        check=True,
        env={**os.environ, "DATABASE_URL": TEST_DB},
        capture_output=True,
    )
    yield


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def _clean_tables(_database):
    yield
    from app.db import get_engine

    async with get_engine().begin() as conn:
        tables = (
            (
                await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'")
                )
            )
            .scalars()
            .all()
        )
        await conn.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE"))


@pytest_asyncio.fixture(loop_scope="session")
async def client():
    from app.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture(loop_scope="session")
async def db():
    from app.db import get_session_factory

    async with get_session_factory()() as s:
        yield s


# ------------------------------------------------------------------ helpers
def next_weekday(weekday: int, weeks_ahead: int = 1) -> date:
    today = date.today()
    return today + timedelta(days=(weekday - today.weekday()) % 7 + 7 * weeks_ahead)


async def login(client: httpx.AsyncClient, email: str, password: str) -> dict:
    r = await client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def create_platform_admin(email="root@ayudio.example", password="root-password-123") -> dict:
    from app.db import session_scope
    from app.models import User, UserRole
    from app.security import hash_password

    async with session_scope() as s:
        s.add(User(email=email, full_name="Root", password_hash=hash_password(password), role=UserRole.PLATFORM_ADMIN))
    return {"email": email, "password": password}


WEEK_HOURS = [{"weekday": d, "start": "09:00", "end": "19:00"} for d in range(6)]


async def onboard_company(client, root_headers, slug="acme", admin_email=None, password="company-pass-123"):
    """Creates a company through the platform API and returns ids + admin headers."""
    admin_email = admin_email or f"owner@{slug}.example"
    r = await client.post(
        "/platform/companies",
        headers=root_headers,
        json={
            "slug": slug,
            "name": f"Salon {slug}",
            "contact_email": f"hola@{slug}.example",
            "admin_notification_email": f"alerts@{slug}.example",
            "first_branch": {"name": "Centro", "slug": "centro", "address": "Calle 1", "hours": WEEK_HOURS},
            "admin_email": admin_email,
            "admin_full_name": "Owner",
            "admin_password": password,
            "min_booking_notice_minutes": 0,
        },
    )
    assert r.status_code == 201, r.text
    company = r.json()
    headers = await login(client, admin_email, password)
    branches = (await client.get("/admin/branches", headers=headers)).json()
    return {"company": company, "headers": headers, "branch_id": branches[0]["id"]}


async def add_service_and_pro(
    client,
    tenant,
    name="Masaje",
    minutes=60,
    buffer=10,
    price=35000,
    pro_name="Ana",
    pro_email="ana@test.cl",
    days=range(6),
    start="09:00",
    end="19:00",
    branch_id=None,
):
    h = tenant["headers"]
    r = await client.post(
        "/admin/services",
        headers=h,
        json={
            "name": name,
            "category": "Masajes",
            "duration_minutes": minutes,
            "buffer_minutes": buffer,
            "price": price,
        },
    )
    assert r.status_code == 201, r.text
    service = r.json()
    r = await client.post(
        "/admin/professionals",
        headers=h,
        json={
            "branch_id": branch_id or tenant["branch_id"],
            "full_name": pro_name,
            "email": pro_email,
            "services": [{"service_id": service["id"]}],
            "schedule": [{"weekday": d, "start": start, "end": end} for d in days],
        },
    )
    assert r.status_code == 201, r.text
    return service, r.json()


async def identify(
    client, company_id, external_id="56911112222", channel="whatsapp", full_name="María", email="maria@test.cl"
):
    r = await client.post(
        f"/internal/companies/{company_id}/clients/identify",
        headers=INTERNAL,
        json={"channel": channel, "external_id": external_id},
    )
    assert r.status_code == 200, r.text
    cid = r.json()["client"]["id"]
    if full_name or email:
        r = await client.patch(
            f"/internal/companies/{company_id}/clients/{cid}",
            headers=INTERNAL,
            json={k: v for k, v in {"full_name": full_name, "email": email}.items() if v},
        )
        assert r.status_code == 200, r.text
    return cid


def local_iso(d: date, hh: int, mm: int = 0, tz="America/Santiago") -> str:
    from zoneinfo import ZoneInfo

    return datetime.combine(d, time(hh, mm), tzinfo=ZoneInfo(tz)).isoformat()


async def jobs(db_session_factory=None, kind: str | None = None) -> list:
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Job

    async with session_scope() as s:
        stmt = select(Job).order_by(Job.id)
        if kind:
            stmt = stmt.where(Job.kind == kind)
        return list((await s.execute(stmt)).scalars())


@pytest_asyncio.fixture(loop_scope="session")
async def root(client):
    creds = await create_platform_admin()
    return await login(client, creds["email"], creds["password"])


@pytest_asyncio.fixture(loop_scope="session")
async def tenant(client, root):
    return await onboard_company(client, root, "acme")


def uid() -> str:
    return str(uuid.uuid4())
