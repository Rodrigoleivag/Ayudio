"""iCalendar (.ics) attachments. Stable UID + increasing SEQUENCE so calendar apps update in place."""

from datetime import datetime, timedelta

from icalendar import Alarm, Calendar, Event

from .timeutil import utcnow


def build_ics(
    *,
    uid: str,
    sequence: int,
    summary: str,
    description: str,
    location: str,
    starts_at: datetime,
    ends_at: datetime,
    cancelled: bool = False,
    organizer_name: str = "",
) -> str:
    cal = Calendar()
    cal.add("prodid", "-//Ayudio//Reservas//ES")
    cal.add("version", "2.0")
    cal.add("method", "PUBLISH")
    ev = Event()
    ev.add("uid", uid)
    ev.add("sequence", sequence)
    ev.add("dtstamp", utcnow())
    ev.add("dtstart", starts_at)
    ev.add("dtend", ends_at)
    ev.add("summary", summary)
    ev.add("description", description)
    if location:
        ev.add("location", location)
    ev.add("status", "CANCELLED" if cancelled else "CONFIRMED")
    if organizer_name:
        ev.add("x-organizer-name", organizer_name)
    if not cancelled:
        alarm = Alarm()
        alarm.add("action", "DISPLAY")
        alarm.add("description", f"Recordatorio: {summary}")
        alarm.add("trigger", timedelta(hours=-2))
        ev.add_component(alarm)
    cal.add_component(ev)
    return cal.to_ical().decode("utf-8")
