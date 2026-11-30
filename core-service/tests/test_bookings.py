"""End-to-end booking lifecycle through the real HTTP APIs (admin + internal)."""

import asyncio

from conftest import INTERNAL, add_service_and_pro, identify, jobs, local_iso, next_weekday


async def test_availability_and_booking_emails_to_client_and_professional(client, tenant):
    service, pro = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    monday = next_weekday(0)
    r = await client.get(
        f"/internal/companies/{cid}/availability",
        headers=INTERNAL,
        params={"service_id": service["id"], "date_from": monday.isoformat(), "limit": 50},
    )
    assert r.status_code == 200, r.text
    slots = r.json()["slots"]
    assert slots[0]["local_time"] == "09:00" and slots[0]["professional_name"] == "Ana"
    assert slots[-1]["local_time"] == "18:00"  # 60-min service must end by 19:00

    client_id = await identify(client, cid)
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": local_iso(monday, 10),
            "channel": "whatsapp",
            "idempotency_key": "k1",
        },
    )
    assert r.status_code == 201, r.text
    booking = r.json()
    assert booking["status"] == "confirmed" and booking["price"] == 35000 and len(booking["code"]) == 8
    assert booking["local_time"] == "10:00"

    emails = await jobs(kind="email.send")
    to = sorted(j.payload["to"] for j in emails)
    assert to == ["alerts@acme.example", "ana@test.cl", "maria@test.cl"]
    assert all(j.payload["ics"] for j in emails if j.payload["meta"]["audience"] != "admin")
    assert [j.kind for j in await jobs(kind="calendar.upsert")] == ["calendar.upsert"]

    # Booking occupies 10:00-11:00 + 10 min cleanup = until 11:10. 9:00 is also gone because its own cleanup
    # (10:00-10:10) would run into the 10:00 appointment. Next grid slot after 11:10 is 11:15.
    r = await client.get(
        f"/internal/companies/{cid}/availability",
        headers=INTERNAL,
        params={"service_id": service["id"], "date_from": monday.isoformat(), "limit": 50},
    )
    times = [s["local_time"] for s in r.json()["slots"]]
    assert "10:00" not in times and "10:45" not in times and "09:00" not in times
    assert times[0] == "11:15"


async def test_idempotent_retry_returns_same_booking(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    body = {
        "client_id": client_id,
        "service_id": service["id"],
        "starts_at": local_iso(next_weekday(1), 11),
        "channel": "whatsapp",
        "idempotency_key": "same-key",
    }
    a = (await client.post(f"/internal/companies/{cid}/bookings", headers=INTERNAL, json=body)).json()
    b = await client.post(f"/internal/companies/{cid}/bookings", headers=INTERNAL, json=body)
    assert b.status_code == 201 and b.json()["id"] == a["id"]
    assert len(await jobs(kind="calendar.upsert")) == 1


async def test_concurrent_requests_cannot_double_book(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    starts = local_iso(next_weekday(2), 15)
    clients = [await identify(client, cid, external_id=f"5690000000{i}", email=f"c{i}@t.cl") for i in range(6)]

    async def attempt(client_id):
        return await client.post(
            f"/internal/companies/{cid}/bookings",
            headers=INTERNAL,
            json={"client_id": client_id, "service_id": service["id"], "starts_at": starts, "channel": "whatsapp"},
        )

    results = await asyncio.gather(*(attempt(c) for c in clients))
    codes = sorted(r.status_code for r in results)
    assert codes.count(201) == 1, [r.text for r in results]
    assert all(c == 409 for c in codes if c != 201)
    assert {r.json()["error"] for r in results if r.status_code == 409} == {"slot_unavailable"}


async def test_unavailable_slot_offers_alternatives(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": local_iso(next_weekday(0), 20),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "slot_unavailable" and body["details"]["alternatives"]


async def test_profile_required_before_booking(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid, full_name=None, email=None)
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": local_iso(next_weekday(0), 10),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 400 and r.json()["error"] == "client_profile_incomplete"


async def test_validate_is_a_dry_run(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    r = await client.post(
        f"/internal/companies/{cid}/bookings/validate",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": local_iso(next_weekday(0), 10),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["price"] == 35000 and "code" not in r.json()
    assert {j.kind for j in await jobs()} == {"knowledge.catalog_sync"}  # no emails, no calendar jobs
    r = await client.get(f"/internal/companies/{cid}/clients/{client_id}/bookings", headers=INTERNAL)
    assert r.json() == []


async def test_reschedule_and_cancel_with_policy(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    day = next_weekday(3)
    b = (
        await client.post(
            f"/internal/companies/{cid}/bookings",
            headers=INTERNAL,
            json={
                "client_id": client_id,
                "service_id": service["id"],
                "starts_at": local_iso(day, 10),
                "channel": "whatsapp",
            },
        )
    ).json()

    r = await client.post(
        f"/internal/companies/{cid}/bookings/{b['code']}/reschedule",
        headers=INTERNAL,
        json={"client_id": client_id, "starts_at": local_iso(day, 16)},
    )
    assert r.status_code == 200, r.text
    assert r.json()["local_time"] == "16:00"
    # old slot is free again
    avail = (
        await client.get(
            f"/internal/companies/{cid}/availability",
            headers=INTERNAL,
            params={"service_id": service["id"], "date_from": day.isoformat(), "limit": 50},
        )
    ).json()["slots"]
    assert "10:00" in [s["local_time"] for s in avail]

    # another client cannot cancel it (ownership), and gets a not-found (no information leak)
    other = await identify(client, cid, external_id="56999999999", email="x@t.cl")
    r = await client.post(
        f"/internal/companies/{cid}/bookings/{b['code']}/cancel", headers=INTERNAL, json={"client_id": other}
    )
    assert r.status_code == 404

    r = await client.post(
        f"/internal/companies/{cid}/bookings/{b['code']}/cancel",
        headers=INTERNAL,
        json={"client_id": client_id, "reason": "viaje"},
    )
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert r.json()["cancellation_fee"] == 0  # more than 24h ahead
    kinds = [j.kind for j in await jobs() if j.kind.startswith("calendar")]
    assert kinds == ["calendar.upsert", "calendar.upsert", "calendar.delete"]


async def test_late_cancellation_fee_and_late_reschedule_blocked(client, tenant):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    service, _ = await add_service_and_pro(client, tenant, days=range(7), start="00:00", end="23:59")
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    soon = (datetime.now(ZoneInfo("America/Santiago")) + timedelta(hours=3)).replace(second=0, microsecond=0)
    soon = soon.replace(minute=(soon.minute // 15) * 15)
    # branch hours of the fixture do not include Sundays; add an "extra" window to be independent of today's weekday
    h = tenant["headers"]
    pros = (await client.get("/admin/professionals", headers=h)).json()
    r = await client.post(
        "/admin/exceptions",
        headers=h,
        json={
            "branch_id": tenant["branch_id"],
            "professional_id": pros[0]["id"],
            "kind": "extra",
            "starts_at": (soon - timedelta(hours=1)).isoformat(),
            "ends_at": (soon + timedelta(hours=3)).isoformat(),
        },
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": soon.isoformat(),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 201, r.text
    code = r.json()["code"]
    r = await client.post(
        f"/internal/companies/{cid}/bookings/{code}/reschedule",
        headers=INTERNAL,
        json={"client_id": client_id, "starts_at": (soon + timedelta(hours=1)).isoformat()},
    )
    assert r.status_code == 409 and r.json()["error"] == "late_change_not_allowed"
    r = await client.post(
        f"/internal/companies/{cid}/bookings/{code}/cancel", headers=INTERNAL, json={"client_id": client_id}
    )
    assert r.status_code == 200
    assert r.json()["late_cancellation"] is True and r.json()["cancellation_fee"] == 17500


async def test_active_booking_limit(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    cid = tenant["company"]["id"]
    client_id = await identify(client, cid)
    day = next_weekday(4)
    for hour in (9, 11, 13):
        r = await client.post(
            f"/internal/companies/{cid}/bookings",
            headers=INTERNAL,
            json={
                "client_id": client_id,
                "service_id": service["id"],
                "starts_at": local_iso(day, hour),
                "channel": "whatsapp",
            },
        )
        assert r.status_code == 201
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": local_iso(day, 15),
            "channel": "whatsapp",
        },
    )
    assert r.status_code == 409 and r.json()["error"] == "too_many_active_bookings"


async def test_price_override_per_professional_and_any_professional(client, tenant):
    h = tenant["headers"]
    service, ana = await add_service_and_pro(client, tenant)
    r = await client.post(
        "/admin/professionals",
        headers=h,
        json={
            "branch_id": tenant["branch_id"],
            "full_name": "Bea Senior",
            "email": "bea@test.cl",
            "services": [{"service_id": service["id"], "price_override": 45000}],
            "schedule": [{"weekday": d, "start": "09:00", "end": "19:00"} for d in range(6)],
        },
    )
    bea = r.json()
    cid = tenant["company"]["id"]
    svc_list = (await client.get(f"/internal/companies/{cid}/services", headers=INTERNAL)).json()
    assert svc_list[0]["price_label"] == "desde $35.000 hasta $45.000"
    client_id = await identify(client, cid)
    r = await client.post(
        f"/internal/companies/{cid}/bookings",
        headers=INTERNAL,
        json={
            "client_id": client_id,
            "service_id": service["id"],
            "starts_at": local_iso(next_weekday(0), 12),
            "professional_id": bea["id"],
            "channel": "whatsapp",
        },
    )
    assert r.json()["price"] == 45000 and r.json()["professional"]["name"] == "Bea Senior"


async def test_admin_marks_completed_only_for_past(client, tenant):
    service, _ = await add_service_and_pro(client, tenant)
    h = tenant["headers"]
    r = await client.post(
        "/admin/bookings",
        headers=h,
        json={"client_full_name": "Walk-in", "service_id": service["id"], "starts_at": local_iso(next_weekday(0), 9)},
    )
    assert r.status_code == 201, r.text
    r = await client.post(f"/admin/bookings/{r.json()['id']}/status", headers=h, json={"status": "completed"})
    assert r.status_code == 409 and r.json()["error"] == "future_booking"


async def test_admin_agenda_by_local_day_and_naive_exception_times(client, tenant):
    service, pro = await add_service_and_pro(client, tenant)
    h = tenant["headers"]
    day = next_weekday(0)
    # 23:30 local on `day` is already the next day in UTC: must still belong to `day`'s agenda
    r = await client.post(
        "/admin/exceptions",
        headers=h,
        json={
            "branch_id": tenant["branch_id"],
            "professional_id": pro["id"],
            "kind": "extra",
            "starts_at": f"{day.isoformat()}T22:00:00",
            "ends_at": f"{day.isoformat()}T23:59:00",
        },
    )
    assert r.status_code == 201, r.text
    from datetime import datetime as _dt

    assert _dt.fromisoformat(r.json()["starts_at"]) == _dt.fromisoformat(local_iso(day, 22))  # interpreted as local
    for hh, mm in ((9, 0), (22, 30)):
        await client.post(
            "/admin/bookings",
            headers=h,
            json={"client_full_name": "X", "service_id": service["id"], "starts_at": local_iso(day, hh, mm)},
        )
    agenda = (await client.get("/admin/bookings", headers=h, params={"day": day.isoformat()})).json()
    assert [b["local_time"] for b in agenda["items"]] == ["09:00", "22:30"]
    nxt = (
        await client.get(
            "/admin/bookings", headers=h, params={"day": (day + __import__("datetime").timedelta(days=1)).isoformat()}
        )
    ).json()
    assert nxt["items"] == []
