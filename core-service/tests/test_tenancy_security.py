"""Multi-tenant isolation and role-based access."""

import uuid

from conftest import INTERNAL, add_service_and_pro, identify, local_iso, login, next_weekday, onboard_company
from sqlalchemy import text


async def test_company_admin_cannot_touch_other_company(client, root):
    a = await onboard_company(client, root, "salon-a")
    b = await onboard_company(client, root, "salon-b")
    svc_b, pro_b = await add_service_and_pro(client, b, name="Secreto B")

    # listing only shows own data
    names = [s["name"] for s in (await client.get("/admin/services", headers=a["headers"])).json()]
    assert "Secreto B" not in names
    # direct access by id is a 404, not a leak
    assert (
        await client.patch(f"/admin/services/{svc_b['id']}", headers=a["headers"], json={"price": 1})
    ).status_code == 404
    assert (await client.get(f"/admin/professionals/{pro_b['id']}", headers=a["headers"])).status_code == 404
    assert (await client.get(f"/admin/branches/{b['branch_id']}", headers=a["headers"])).status_code == 404
    # cannot attach another company's service to own professional
    r = await client.post(
        "/admin/professionals",
        headers=a["headers"],
        json={"branch_id": a["branch_id"], "full_name": "X", "services": [{"service_id": svc_b["id"]}]},
    )
    assert r.status_code == 422
    # cannot create a professional in another company's branch
    r = await client.post(
        "/admin/professionals", headers=a["headers"], json={"branch_id": b["branch_id"], "full_name": "X"}
    )
    assert r.status_code == 404
    # X-Company-Id is ignored for non-platform admins
    r = await client.get("/admin/company", headers={**a["headers"], "X-Company-Id": b["company"]["id"]})
    assert r.json()["slug"] == "salon-a"
    # company admin cannot use platform endpoints
    assert (await client.get("/platform/companies", headers=a["headers"])).status_code == 403


async def test_internal_api_is_tenant_scoped(client, root):
    a = await onboard_company(client, root, "salon-a")
    b = await onboard_company(client, root, "salon-b")
    svc_b, _ = await add_service_and_pro(client, b)
    ca, cb = a["company"]["id"], b["company"]["id"]
    client_a = await identify(client, ca)
    # a client of A cannot book a service of B through A's company
    r = await client.post(
        f"/internal/companies/{ca}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_a,
            "service_id": svc_b["id"],
            "starts_at": local_iso(next_weekday(0), 10),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 404
    # nor through B's company (client belongs to A)
    r = await client.post(
        f"/internal/companies/{cb}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_a,
            "service_id": svc_b["id"],
            "starts_at": local_iso(next_weekday(0), 10),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 404
    # the same WhatsApp user is a different client in each company
    client_b = await identify(client, cb)
    assert client_a != client_b
    # booking code of B is invisible from A
    bk = (
        await client.post(
            f"/internal/companies/{cb}/bookings",
            headers=INTERNAL,
            json={
                "client_id": client_b,
                "service_id": svc_b["id"],
                "starts_at": local_iso(next_weekday(0), 10),
                "channel": "whatsapp",
            },
        )
    ).json()
    r = await client.post(
        f"/internal/companies/{ca}/bookings/{bk['code']}/cancel", headers=INTERNAL, json={"client_id": client_a}
    )
    assert r.status_code == 404


async def test_internal_api_requires_key(client, tenant):
    cid = tenant["company"]["id"]
    assert (await client.get(f"/internal/companies/{cid}/services")).status_code == 401
    assert (
        await client.get(f"/internal/companies/{cid}/services", headers={"X-Internal-Api-Key": "nope"})
    ).status_code == 401


async def test_branch_manager_is_limited_to_its_branch(client, tenant):
    h = tenant["headers"]
    r = await client.post(
        "/admin/branches",
        headers=h,
        json={"name": "Norte", "slug": "norte", "hours": [{"weekday": 0, "start": "10:00", "end": "18:00"}]},
    )
    north = r.json()["id"]
    r = await client.post(
        "/admin/users",
        headers=h,
        json={
            "email": "mgr@acme.example",
            "full_name": "Mgr",
            "password": "manager-pass-1",
            "role": "branch_manager",
            "branch_id": north,
        },
    )
    assert r.status_code == 201, r.text
    mh = await login(client, "mgr@acme.example", "manager-pass-1")
    svc, pro_centro = await add_service_and_pro(client, tenant)  # professional in "Centro"
    # manager sees only its branch
    assert [b["slug"] for b in (await client.get("/admin/branches", headers=mh)).json()] == ["norte"]
    assert (await client.get("/admin/professionals", headers=mh)).json() == []
    assert (await client.get(f"/admin/professionals/{pro_centro['id']}", headers=mh)).status_code == 403
    # can manage staff of its own branch
    r = await client.post(
        "/admin/professionals",
        headers=mh,
        json={"branch_id": north, "full_name": "Norteña", "services": [{"service_id": svc["id"]}]},
    )
    assert r.status_code == 201
    # cannot create staff elsewhere, nor change company settings, services, channels or users
    assert (
        await client.post("/admin/professionals", headers=mh, json={"branch_id": tenant["branch_id"], "full_name": "X"})
    ).status_code == 403
    assert (await client.patch("/admin/company", headers=mh, json={"name": "Hack"})).status_code == 403
    assert (
        await client.post(
            "/admin/services", headers=mh, json={"name": "X", "category": "X", "duration_minutes": 10, "price": 1}
        )
    ).status_code == 403
    assert (await client.get("/admin/channels", headers=mh)).status_code == 403
    assert (await client.get("/admin/users", headers=mh)).status_code == 403


async def test_platform_admin_scopes_with_header(client, root, tenant):
    assert (await client.get("/admin/company", headers=root)).status_code == 400
    r = await client.get("/admin/company", headers={**root, "X-Company-Id": tenant["company"]["id"]})
    assert r.status_code == 200 and r.json()["slug"] == "acme"
    r = await client.patch(f"/platform/companies/{tenant['company']['id']}", headers=root, json={"active": False})
    assert r.status_code == 200
    # disabled tenant: admin login refused, internal API refuses, public site hidden
    r = await client.post("/auth/login", json={"email": "owner@acme.example", "password": "company-pass-123"})
    assert r.status_code == 403
    assert (
        await client.get(f"/internal/companies/{tenant['company']['id']}/context", headers=INTERNAL)
    ).status_code == 404
    assert (await client.get("/public/sites/acme")).status_code == 404


async def test_channel_credentials_encrypted_and_resolution(client, tenant, db):
    h = tenant["headers"]
    channels = {c["channel"]: c for c in (await client.get("/admin/channels", headers=h)).json()}
    assert channels["whatsapp"]["enabled"] is True and channels["telegram"]["enabled"] is False  # defaults
    # cannot enable Telegram without credentials
    r = await client.put("/admin/channels/telegram", headers=h, json={"enabled": True})
    assert r.status_code == 422
    r = await client.put(
        "/admin/channels/whatsapp",
        headers=h,
        json={
            "enabled": True,
            "external_id": "PNID-123",
            "public_handle": "+56 9 1234 5678",
            "credentials": {"access_token": "EAAG-secret-token", "app_secret": "app-secret-xyz"},
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["credential_keys"] == ["access_token", "app_secret"] and "EAAG" not in r.text
    raw = (
        await db.execute(text("SELECT credentials_encrypted FROM channel_configs WHERE external_id='PNID-123'"))
    ).scalar()
    assert raw and "EAAG-secret-token" not in raw  # encrypted at rest

    r = await client.get(
        "/internal/channels/resolve", headers=INTERNAL, params={"channel": "whatsapp", "external_id": "PNID-123"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["company_slug"] == "acme" and body["enabled"] is True
    assert body["credentials"]["access_token"] == "EAAG-secret-token"
    # credentials are only reachable with the internal key
    assert (
        await client.get("/internal/channels/resolve", params={"channel": "whatsapp", "external_id": "PNID-123"})
    ).status_code == 401


async def test_phone_number_id_unique_across_companies(client, root):
    a = await onboard_company(client, root, "salon-a")
    b = await onboard_company(client, root, "salon-b")
    body = {"enabled": True, "external_id": "SAME-PNID", "credentials": {"access_token": "t"}}
    assert (await client.put("/admin/channels/whatsapp", headers=a["headers"], json=body)).status_code == 200
    assert (await client.put("/admin/channels/whatsapp", headers=b["headers"], json=body)).status_code == 409


async def test_unknown_ids_and_tokens(client, tenant):
    assert (await client.get("/admin/company", headers={"Authorization": "Bearer garbage"})).status_code == 401
    cid = tenant["company"]["id"]
    r = await client.get(f"/internal/companies/{uuid.uuid4()}/context", headers=INTERNAL)
    assert r.status_code == 404
    r = await client.get(
        f"/internal/companies/{cid}/bookings/NOPE1234", headers=INTERNAL, params={"client_id": str(uuid.uuid4())}
    )
    assert r.status_code == 404
