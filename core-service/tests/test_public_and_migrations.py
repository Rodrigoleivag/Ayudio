"""Public site payload (single source of truth) and migration/model consistency."""

import os
import subprocess
import sys
from pathlib import Path

from conftest import add_service_and_pro


async def test_public_site_is_built_from_database(client, tenant):
    h = tenant["headers"]
    service, _ = await add_service_and_pro(client, tenant, name="Masaje Relajante", price=35000)
    await client.post("/admin/faqs", headers=h, json={"question": "¿Pago?", "answer": "En el local."})
    await client.put(
        "/admin/channels/whatsapp",
        headers=h,
        json={
            "enabled": True,
            "external_id": "PN1",
            "public_handle": "+56 9 1234 5678",
            "credentials": {"access_token": "t"},
        },
    )
    site = (await client.get("/public/sites/acme")).json()
    assert site["company"]["name"] == "Salon acme"
    item = site["services"][0]["items"][0]
    assert item["name"] == "Masaje Relajante" and item["price_label"] == "$35.000" and item["bookable"]
    assert site["faqs"] == [{"question": "¿Pago?", "answer": "En el local."}]
    assert site["contact_channels"]["whatsapp"] == {"enabled": True, "url": "https://wa.me/56912345678"}
    assert site["contact_channels"]["telegram"]["enabled"] is False
    assert site["branches"][0]["hours_text"].startswith("lunes 09:00-19:00")
    # price change in the admin is immediately reflected (no duplicated content to update)
    await client.patch(f"/admin/services/{service['id']}", headers=h, json={"price": 38000})
    site = (await client.get("/public/sites/acme")).json()
    assert site["services"][0]["items"][0]["price_label"] == "$38.000"
    assert "credentials" not in str(site)


def test_models_and_migrations_are_in_sync():
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "check"], cwd=root, capture_output=True, text=True, env={**os.environ}
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_migrations_downgrade_and_upgrade_cleanly():
    """Every migration must be reversible (runs on a scratch database)."""
    import asyncio

    from conftest import TEST_DB
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    base, name = TEST_DB.rsplit("/", 1)
    scratch = f"{base}/{name}_migrations"

    async def recreate():
        eng = create_async_engine(base + "/postgres", isolation_level="AUTOCOMMIT")
        async with eng.connect() as c:
            await c.execute(text(f'DROP DATABASE IF EXISTS "{name}_migrations" WITH (FORCE)'))
            await c.execute(
                text(
                    f"CREATE DATABASE \"{name}_migrations\" ENCODING 'UTF8' LC_COLLATE 'C.UTF-8' "
                    "LC_CTYPE 'C.UTF-8' TEMPLATE template0"
                )
            )
        await eng.dispose()

    # run in a separate thread: asyncio.run() must not touch the session event loop used by async tests
    import threading

    t = threading.Thread(target=lambda: asyncio.run(recreate()))
    t.start()
    t.join()
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "DATABASE_URL": scratch}
    for args in (["upgrade", "head"], ["downgrade", "base"], ["upgrade", "head"]):
        r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=root, capture_output=True, text=True, env=env)
        assert r.returncode == 0, f"alembic {' '.join(args)} failed:\n{r.stderr[-2000:]}"
