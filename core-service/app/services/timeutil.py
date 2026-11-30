"""Timezone helpers. Rule: store UTC (timestamptz), compute schedules in the branch's local zone."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

WEEKDAYS_ES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS_ES = [
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
]


def utcnow() -> datetime:
    return datetime.now(UTC)


def local_dt(d: date, t: time, tz: ZoneInfo) -> datetime:
    """Aware datetime for a wall-clock time in `tz` (DST-safe via zoneinfo)."""
    return datetime.combine(d, t, tzinfo=tz)


def ensure_aware(dt: datetime, tz: ZoneInfo) -> datetime:
    """Naive datetimes are interpreted as local wall-clock time in `tz`."""
    return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt


def daterange(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def format_local(dt: datetime, tz: ZoneInfo) -> str:
    """e.g. 'martes 2 de diciembre, 10:30'."""
    loc = dt.astimezone(tz)
    return f"{WEEKDAYS_ES[loc.weekday()]} {loc.day} de {MONTHS_ES[loc.month - 1]}, {loc:%H:%M}"


def format_price_range(prices: list[int], currency: str, *, short: bool = False) -> str:
    """'$35.000', 'desde $35.000' (short) or 'desde $35.000 hasta $45.000'."""
    lo, hi = min(prices), max(prices)
    if lo == hi:
        return format_price(lo, currency)
    if short:
        return f"desde {format_price(lo, currency)}"
    return f"desde {format_price(lo, currency)} hasta {format_price(hi, currency)}"


def format_price(amount: int, currency: str) -> str:
    if currency.upper() == "CLP":
        return "$" + f"{amount:,.0f}".replace(",", ".")
    return f"{amount / 100:,.2f} {currency.upper()}"
