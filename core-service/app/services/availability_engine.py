"""Pure availability computation (no I/O, no clock) — exhaustively unit-tested.

Free time for a professional =
    (branch regular hours ∩ professional regular hours)  ∪  professional "extra" hours
  − branch blocks − professional blocks − existing bookings (including cleanup buffer).

A slot at `start` is offered when:
  * [start, start + duration) fits inside the free time (the appointment itself), and
  * [start, start + duration + buffer) does not overlap another booking or block
    (cleanup may run past closing time, but never into another client's appointment), and
  * earliest <= start <= latest (minimum notice / booking horizon), and
  * start is aligned to the grid (local wall-clock minutes multiple of `grid_minutes`).
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .timeutil import daterange, local_dt

Interval = tuple[datetime, datetime]
WeeklyHours = dict[int, list[tuple[time, time]]]  # weekday (0=Mon) -> [(start, end)]


@dataclass
class ProfessionalInput:
    id: str
    name: str
    branch_id: str
    weekly: WeeklyHours
    extras: list[Interval] = field(default_factory=list)
    blocks: list[Interval] = field(default_factory=list)
    busy: list[Interval] = field(default_factory=list)  # bookings: [starts_at, blocked_until)


@dataclass
class BranchInput:
    id: str
    tz: ZoneInfo
    weekly: WeeklyHours
    blocks: list[Interval] = field(default_factory=list)


@dataclass(frozen=True)
class Slot:
    starts_at: datetime
    ends_at: datetime
    professional_id: str
    professional_name: str
    branch_id: str


def _intersect_day(a: list[tuple[time, time]], b: list[tuple[time, time]]) -> list[tuple[time, time]]:
    out = []
    for a0, a1 in a:
        for b0, b1 in b:
            s, e = max(a0, b0), min(a1, b1)
            if s < e:
                out.append((s, e))
    return out


def merge(intervals: list[Interval]) -> list[Interval]:
    out: list[Interval] = []
    for s, e in sorted(i for i in intervals if i[0] < i[1]):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def subtract(base: list[Interval], cut: list[Interval]) -> list[Interval]:
    result = merge(base)
    for c0, c1 in merge(cut):
        nxt: list[Interval] = []
        for s, e in result:
            if c1 <= s or c0 >= e:
                nxt.append((s, e))
                continue
            if s < c0:
                nxt.append((s, c0))
            if c1 < e:
                nxt.append((c1, e))
        result = nxt
    return result


def _overlaps(s: datetime, e: datetime, intervals: list[Interval]) -> bool:
    return any(s < i1 and e > i0 for i0, i1 in intervals)


def _align_up(dt: datetime, tz: ZoneInfo, grid: int) -> datetime:
    """Round up to the next local wall-clock time whose minutes-since-midnight is a multiple of grid."""
    loc = dt.astimezone(tz)
    base = loc.replace(second=0, microsecond=0)
    if base < loc:
        base += timedelta(minutes=1)
    rem = (base.hour * 60 + base.minute) % grid
    if rem:
        base += timedelta(minutes=grid - rem)
    return base


def working_intervals(prof: ProfessionalInput, branch: BranchInput, start: date, end: date) -> list[Interval]:
    windows: list[Interval] = []
    for d in daterange(start, end):
        wd = d.weekday()
        for s, e in _intersect_day(branch.weekly.get(wd, []), prof.weekly.get(wd, [])):
            windows.append((local_dt(d, s, branch.tz), local_dt(d, e, branch.tz)))
    windows.extend(prof.extras)
    return merge(windows)


def compute_slots(
    *,
    branches: dict[str, BranchInput],
    professionals: list[ProfessionalInput],
    date_from: date,
    date_to: date,
    duration: timedelta,
    buffer: timedelta,
    grid_minutes: int,
    earliest: datetime,
    latest: datetime,
) -> list[Slot]:
    slots: list[Slot] = []
    for prof in professionals:
        branch = branches[prof.branch_id]
        windows = working_intervals(prof, branch, date_from, date_to)
        unavailable = merge(branch.blocks + prof.blocks + prof.busy)
        free = subtract(windows, unavailable)
        for f0, f1 in free:
            cur = _align_up(max(f0, earliest), branch.tz, grid_minutes)
            step = timedelta(minutes=grid_minutes)
            while cur + duration <= f1 and cur <= latest:
                if not _overlaps(cur, cur + duration + buffer, unavailable):
                    slots.append(Slot(cur, cur + duration, prof.id, prof.name, prof.branch_id))
                cur += step
    # Restrict to the requested local date range (extras may spill outside).
    slots = [s for s in slots if date_from <= s.starts_at.astimezone(branches[s.branch_id].tz).date() <= date_to]
    slots.sort(key=lambda s: (s.starts_at, s.professional_name))
    return slots
