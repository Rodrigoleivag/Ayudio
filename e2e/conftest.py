"""Cross-service E2E: real bot-service engine + real core-service API + PostgreSQL.
Only Meta's Graph API (respx) and the LLM (scripted, reads real tool results) are simulated."""

import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "core-service"), str(ROOT / "bot-service")]
DB = os.environ.get("E2E_DATABASE_URL", "postgresql+asyncpg://postgres@localhost:5434/ayudio_e2e")
os.environ.update(
    {
        "DATABASE_URL": DB,
        "ENVIRONMENT": "test",
        "INTERNAL_API_KEY": "e2e-key",
        "JWT_SECRET": "e2e-jwt-secret-0123456789",
        "SECRETS_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "EMAIL_BACKEND": "console",
        "EMBEDDING_PROVIDER": "hash",
        "LLM_PROVIDER": "mock",
        "REDIS_URL": "",
        "WHATSAPP_APP_SECRET": "e2e-app-secret",
        "LOG_LEVEL": "WARNING",
        "SEED_PASSWORD": "seed-password-123",
        # pinned so a developer's shell/.env cannot leak into tests
        "BOT_INTERNAL_URL": "http://bot:8000",
        "WHATSAPP_GRAPH_BASE": "https://graph.facebook.com/v21.0",
        "GOOGLE_OAUTH_CLIENT_ID": "",
        "CALENDAR_BACKEND": "none",
        "OCR_PROVIDER": "tesseract",
    }
)

import asyncio  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    base, name = DB.rsplit("/", 1)

    async def recreate():
        eng = create_async_engine(base + "/postgres", isolation_level="AUTOCOMMIT")
        async with eng.connect() as c:
            await c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            await c.execute(
                text(
                    f"CREATE DATABASE \"{name}\" ENCODING 'UTF8' LC_COLLATE 'C.UTF-8' "
                    "LC_CTYPE 'C.UTF-8' TEMPLATE template0"
                )
            )
        await eng.dispose()

    asyncio.run(recreate())
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT / "core-service",
        check=True,
        env={**os.environ},
        capture_output=True,
    )
    yield


@pytest.fixture(scope="session", autouse=True)
def seeded(database):
    """Demo tenants + catalog chunks, shared by all E2E tests."""
    from app.jobs.worker import run_pending
    from app.seed import seed

    async def go():
        await seed()
        await run_pending()
        from app.db import dispose_engine

        await dispose_engine()  # engine was bound to this temporary event loop

    asyncio.run(go())
    yield
