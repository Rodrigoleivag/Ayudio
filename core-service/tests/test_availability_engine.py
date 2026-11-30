"""Unit tests for the pure availability engine."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.services.availability_engine import BranchInput, ProfessionalInput, compute_slots, merge, subtract

SCL = ZoneInfo("America/Santiago")
MON = date(2026, 12, 7)  # a Monday
assert MON.weekday() == 0

WEEKDAYS_9_19 = {wd: [(time(9), time(19))] for wd in range(5)}


def branch(**kw):
    return BranchInput(id="b1", tz=SCL, weekly=kw.pop("weekly", WEEKDAYS_9_19), **kw)


def prof(pid="p1", name="Ana", weekly=None, **kw):
    return ProfessionalInput(id=pid, name=name, branch_id="b1", weekly=weekly or WEEKDAYS_9_19, **kw)


def run(profs, b=None, day_from=MON, day_to=MON, duration=60, buffer=0, grid=15, earliest=None, latest=None):
    return compute_slots(
        branches={"b1": b or branch()},
        professionals=profs,
        date_from=day_from,
        date_to=day_to,
        duration=timedelta(minutes=duration),
        buffer=timedelta(minutes=buffer),
        grid_minutes=grid,
        earliest=earliest or datetime(2000, 1, 1, tzinfo=UTC),
        latest=latest or datetime(2100, 1, 1, tzinfo=UTC),
    )


def L(h, m=0, d=MON):
    return datetime.combine(d, time(h, m), tzinfo=SCL)


def test_basic_day_grid_and_local_times():
    slots = run([prof()], grid=60)
    assert [s.starts_at.astimezone(SCL).hour for s in slots] == list(range(9, 19))
    assert slots[-1].ends_at == L(19)  # last appointment ends exactly at closing


def test_weekday_mapping_is_iso_monday_zero():
    weekend_only = {5: [(time(10), time(12))]}  # Saturday
    assert run([prof(weekly=weekend_only)], b=branch(weekly=weekend_only)) == []  # Monday: nothing
    sat = MON + timedelta(days=5)
    slots = run([prof(weekly=weekend_only)], b=branch(weekly=weekend_only), day_from=sat, day_to=sat, grid=60)
    assert [s.starts_at for s in slots] == [L(10, d=sat), L(11, d=sat)]


def test_intersection_of_branch_and_professional_hours():
    p = prof(weekly={0: [(time(8), time(11)), (time(15), time(21))]})
    slots = run([p], grid=60)
    assert [s.starts_at.astimezone(SCL).hour for s in slots] == [9, 10, 15, 16, 17, 18]


def test_existing_booking_and_buffer_are_respected():
    # Booking 10:00-11:00 with 15 min cleanup -> busy until 11:15
    p = prof(busy=[(L(10), L(11, 15))])
    starts = [s.starts_at for s in run([p], duration=60, buffer=15, grid=15)]
    assert L(9) not in starts  # 9:00 + 60 + 15 buffer overlaps the 10:00 booking
    assert L(8, 45) not in starts  # before opening
    assert L(11, 15) in starts
    assert all(not (L(9) < s < L(11, 15)) for s in starts)


def test_buffer_may_run_past_closing_but_not_into_other_bookings():
    starts = [s.starts_at for s in run([prof()], duration=60, buffer=30, grid=30)]
    assert L(18) in starts  # ends 19:00, cleanup until 19:30 after closing is fine


def test_professional_block_only_affects_that_professional():
    ana = prof("p1", "Ana", blocks=[(L(9), L(19))])  # vacation day
    bea = prof("p2", "Bea")
    slots = run([ana, bea], grid=60)
    assert {s.professional_id for s in slots} == {"p2"}


def test_branch_block_affects_everyone():
    b = branch(blocks=[(L(13), L(15))])
    slots = run([prof("p1"), prof("p2", "Bea")], b=b, grid=60)
    hours = {s.starts_at.astimezone(SCL).hour for s in slots}
    assert 13 not in hours and 14 not in hours
    assert 12 in hours and 15 in hours


def test_booking_of_one_professional_does_not_block_another():
    ana = prof("p1", "Ana", busy=[(L(10), L(11))])
    bea = prof("p2", "Bea")
    ten = [s for s in run([ana, bea], grid=60) if s.starts_at == L(10)]
    assert [s.professional_id for s in ten] == ["p2"]


def test_extra_hours_outside_regular_schedule():
    sunday = MON + timedelta(days=6)
    p = prof(extras=[(L(10, d=sunday), L(12, d=sunday))])
    slots = run([p], day_from=sunday, day_to=sunday, grid=60)
    assert [s.starts_at for s in slots] == [L(10, d=sunday), L(11, d=sunday)]


def test_min_notice_and_horizon():
    earliest = L(12, 7)  # e.g. now + notice; must round up to the grid
    latest = L(15)
    starts = [s.starts_at for s in run([prof()], grid=15, earliest=earliest, latest=latest)]
    assert starts[0] == L(12, 15)
    assert starts[-1] == L(15)


def test_grid_alignment_after_odd_booking_end():
    p = prof(busy=[(L(9), L(9, 50))])
    starts = [s.starts_at for s in run([p], grid=15)]
    assert starts[0] == L(10)


def test_results_are_utc_comparable_and_sorted():
    slots = run([prof("p2", "Bea"), prof("p1", "Ana")], grid=60)
    assert slots == sorted(slots, key=lambda s: (s.starts_at, s.professional_name))
    assert all(s.starts_at.utcoffset() is not None for s in slots)


def test_dst_day_in_santiago_still_produces_local_hours():
    # Chile switches to summer time on the first Sunday of September (00:00 -> 01:00).
    # A Monday right after must still offer 9:00-19:00 local.
    d = date(2026, 9, 7)
    weekly = {d.weekday(): [(time(9), time(19))]}
    slots = run([prof(weekly=weekly)], b=branch(weekly=weekly), day_from=d, day_to=d, grid=60)
    assert slots[0].starts_at.astimezone(SCL).hour == 9
    assert len(slots) == 10


def test_interval_helpers():
    a = [(L(9), L(12)), (L(11), L(13)), (L(15), L(16))]
    assert merge(a) == [(L(9), L(13)), (L(15), L(16))]
    assert subtract([(L(9), L(13))], [(L(10), L(11))]) == [(L(9), L(10)), (L(11), L(13))]
