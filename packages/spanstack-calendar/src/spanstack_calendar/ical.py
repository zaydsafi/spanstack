"""iCalendar (.ics) export/import for the supported subset.

Export: VCALENDAR/VEVENT with UID, DTSTAMP, DTSTART/DTEND (``TZID=`` for
named zones, UTC ``Z`` form otherwise, ``VALUE=DATE`` for all-day), SUMMARY,
LOCATION, DESCRIPTION, RRULE, EXDATE and VALARM (TRIGGER) for reminders.
Lines are CRLF-terminated and folded at 75 octets (UTF-8 safe).

Import: unfolds lines, reads VEVENTs (other components such as VTIMEZONE
are skipped), parses the same property subset plus ``DURATION`` when
``DTEND`` is absent. Floating datetimes (no TZID, no Z) are read as UTC —
this package only deals in timezone-aware datetimes. Unknown properties
are ignored; malformed structure raises :class:`ICalendarError`.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import ICalendarError, InvalidRecurrenceError
from .event import Event, Reminder
from .recurrence import RecurrenceRule

_DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W|(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?)$"
)


# -- text escaping / folding ----------------------------------------------


def escape_text(value: str) -> str:
    """Escape an iCalendar TEXT value (RFC 5545 §3.3.11)."""
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def unescape_text(value: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value):
            nxt = value[index + 1]
            out.append("\n" if nxt in "nN" else nxt)
            index += 2
        else:
            out.append(char)
            index += 1
    return "".join(out)


def fold_line(line: str, limit: int = 75) -> list[str]:
    """Fold a content line to <= ``limit`` octets per physical line."""
    if len(line.encode("utf-8")) <= limit:
        return [line]
    chunks: list[str] = []
    current = ""
    current_bytes = 0
    budget = limit
    for char in line:
        size = len(char.encode("utf-8"))
        if current_bytes + size > budget:
            chunks.append(current)
            current, current_bytes, budget = " ", 1, limit
        current += char
        current_bytes += size
    chunks.append(current)
    return chunks


def unfold_lines(text: str) -> list[str]:
    """Split .ics text into logical lines (undo folding)."""
    physical = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    lines: list[str] = []
    for line in physical:
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        elif line:
            lines.append(line)
    return lines


# -- export -----------------------------------------------------------------


def _format_datetime(value: datetime) -> tuple[str, str]:
    """Return (params, value) for a DTSTART-like property."""
    key = getattr(value.tzinfo, "key", None)
    if key and key not in ("UTC", "Etc/UTC"):
        return f";TZID={key}", value.strftime("%Y%m%dT%H%M%S")
    return "", value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _format_duration(delta: timedelta) -> str:
    sign = "-" if delta < timedelta(0) else ""
    total = abs(int(delta.total_seconds()))
    days, total = divmod(total, 86400)
    hours, total = divmod(total, 3600)
    minutes, seconds = divmod(total, 60)
    out = f"{sign}P"
    if days:
        out += f"{days}D"
    if hours or minutes or seconds or not days:
        out += "T"
        if hours:
            out += f"{hours}H"
        if minutes:
            out += f"{minutes}M"
        if seconds or not (hours or minutes):
            out += f"{seconds}S"
    return out


def event_to_ics_lines(event: Event, *, dtstamp: datetime | None = None) -> list[str]:
    stamp = dtstamp or datetime.now(UTC)
    lines = ["BEGIN:VEVENT", f"UID:{escape_text(event.uid)}"]
    lines.append(f"DTSTAMP:{stamp.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}")
    if event.all_day:
        lines.append(f"DTSTART;VALUE=DATE:{event.start.strftime('%Y%m%d')}")
        lines.append(f"DTEND;VALUE=DATE:{event.end.strftime('%Y%m%d')}")
    else:
        params, value = _format_datetime(event.start)
        lines.append(f"DTSTART{params}:{value}")
        params, value = _format_datetime(event.end)
        lines.append(f"DTEND{params}:{value}")
    lines.append(f"SUMMARY:{escape_text(event.title)}")
    if event.location:
        lines.append(f"LOCATION:{escape_text(event.location)}")
    if event.description:
        lines.append(f"DESCRIPTION:{escape_text(event.description)}")
    if event.recurrence is not None:
        lines.append(f"RRULE:{event.recurrence.to_rrule()}")
    if event.exdates:
        if event.all_day:
            values = ",".join(ex.strftime("%Y%m%d") for ex in event.exdates)
            lines.append(f"EXDATE;VALUE=DATE:{values}")
        else:
            params, _ = _format_datetime(event.exdates[0])
            zone = event.exdates[0].tzinfo
            values = ",".join(_format_datetime(ex.astimezone(zone))[1] for ex in event.exdates)
            lines.append(f"EXDATE{params}:{values}")
    for reminder in event.reminders:
        lines.append("BEGIN:VALARM")
        lines.append(f"ACTION:{reminder.action}")
        lines.append(f"TRIGGER:{_format_duration(-reminder.offset)}")
        lines.append("END:VALARM")
    lines.append("END:VEVENT")
    return lines


def to_ics(
    events: list[Event] | tuple[Event, ...],
    *,
    prodid: str = "-//Spanstack//spanstack-calendar//EN",
    dtstamp: datetime | None = None,
) -> str:
    """Serialize events to a VCALENDAR document (CRLF line endings)."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{prodid}", "CALSCALE:GREGORIAN"]
    for event in events:
        lines.extend(event_to_ics_lines(event, dtstamp=dtstamp))
    lines.append("END:VCALENDAR")
    folded: list[str] = []
    for line in lines:
        folded.extend(fold_line(line))
    return "\r\n".join(folded) + "\r\n"


# -- import -----------------------------------------------------------------


def _parse_property(line: str) -> tuple[str, dict[str, str], str]:
    head, sep, value = line.partition(":")
    if not sep:
        raise ICalendarError(f"malformed iCalendar line: {line!r}")
    parts = head.split(";")
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, _, param_value = part.partition("=")
        params[key.strip().upper()] = param_value.strip().strip('"')
    return parts[0].strip().upper(), params, value


def _parse_datetime_value(params: dict[str, str], value: str) -> datetime:
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        try:
            day = datetime.strptime(value, "%Y%m%d").date()
        except ValueError:
            raise ICalendarError(f"invalid DATE value: {value!r}") from None
        tzid = params.get("TZID")
        tz = _zone(tzid) if tzid else UTC
        return datetime(day.year, day.month, day.day, tzinfo=tz)
    match = re.fullmatch(r"(\d{8}T\d{6})(Z)?", value)
    if not match:
        raise ICalendarError(f"invalid DATE-TIME value: {value!r}")
    try:
        naive = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S")
    except ValueError:
        raise ICalendarError(f"invalid DATE-TIME value: {value!r}") from None
    if match.group(2):
        return naive.replace(tzinfo=UTC)
    tzid = params.get("TZID")
    if tzid:
        return naive.replace(tzinfo=_zone(tzid))
    return naive.replace(tzinfo=UTC)  # floating time: read as UTC (documented)


def _zone(tzid: str) -> ZoneInfo:
    try:
        return ZoneInfo(tzid)
    except (ZoneInfoNotFoundError, ValueError):
        raise ICalendarError(f"unknown TZID: {tzid!r}") from None


def _parse_duration(value: str) -> timedelta:
    match = _DURATION_RE.match(value.strip().upper())
    if not match:
        raise ICalendarError(f"invalid DURATION/TRIGGER value: {value!r}")
    sign = -1 if match.group(1) == "-" else 1
    weeks, days, hours, minutes, seconds = (int(g or 0) for g in match.groups()[1:])
    return sign * timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def _is_date_value(params: dict[str, str], value: str) -> bool:
    return params.get("VALUE", "").upper() == "DATE" or bool(re.fullmatch(r"\d{8}", value.strip()))


def _event_from_properties(props: list[tuple[str, dict[str, str], str]]) -> Event:
    fields: dict[str, tuple[dict[str, str], str]] = {}
    exdates: list[datetime] = []
    reminders: list[Reminder] = []
    alarm: dict[str, str] = {}
    in_alarm = False
    for name, params, value in props:
        if name == "BEGIN" and value.strip().upper() == "VALARM":
            in_alarm, alarm = True, {}
        elif name == "END" and value.strip().upper() == "VALARM":
            in_alarm = False
            if "TRIGGER" in alarm:
                reminders.append(
                    Reminder(
                        offset=-_parse_duration(alarm["TRIGGER"]),
                        action=alarm.get("ACTION", "DISPLAY"),
                    )
                )
        elif in_alarm:
            alarm[name] = value.strip()
        elif name == "EXDATE":
            exdates.extend(_parse_datetime_value(params, item) for item in value.split(",") if item)
        else:
            fields.setdefault(name, (params, value))
    if "DTSTART" not in fields:
        raise ICalendarError("VEVENT without DTSTART")
    start_params, start_value = fields["DTSTART"]
    all_day = _is_date_value(start_params, start_value)
    start = _parse_datetime_value(start_params, start_value)
    if "DTEND" in fields:
        end = _parse_datetime_value(*fields["DTEND"])
    elif "DURATION" in fields:
        end = start + _parse_duration(fields["DURATION"][1])
    else:
        end = start + (timedelta(days=1) if all_day else timedelta(0))
        if not all_day:
            raise ICalendarError("VEVENT without DTEND or DURATION")
    recurrence = None
    if "RRULE" in fields:
        try:
            recurrence = RecurrenceRule.parse(fields["RRULE"][1].strip())
        except InvalidRecurrenceError as exc:
            raise ICalendarError(str(exc)) from exc
    title = unescape_text(fields.get("SUMMARY", ({}, ""))[1]) or "(no title)"
    uid = unescape_text(fields.get("UID", ({}, ""))[1])
    kwargs: dict[str, str] = {}
    if uid:
        kwargs["uid"] = uid
    return Event(
        title=title,
        start=start,
        end=end,
        all_day=all_day,
        location=unescape_text(fields.get("LOCATION", ({}, ""))[1]),
        description=unescape_text(fields.get("DESCRIPTION", ({}, ""))[1]),
        recurrence=recurrence,
        exdates=tuple(exdates),
        reminders=tuple(reminders),
        **kwargs,
    )


def parse_ics(text: str) -> list[Event]:
    """Parse a VCALENDAR document into events (see module docstring)."""
    events: list[Event] = []
    current: list[tuple[str, dict[str, str], str]] | None = None
    depth = 0  # nested non-VEVENT components inside a VEVENT (VALARM handled)
    for line in unfold_lines(text):
        name, params, value = _parse_property(line)
        upper = value.strip().upper()
        if current is None:
            if name == "BEGIN" and upper == "VEVENT":
                current, depth = [], 0
            continue
        if name == "BEGIN" and upper != "VALARM":
            depth += 1
            continue
        if name == "END" and upper == "VEVENT" and depth == 0:
            events.append(_event_from_properties(current))
            current = None
            continue
        if name == "END" and depth > 0 and upper != "VALARM":
            depth -= 1
            continue
        if depth == 0:
            current.append((name, params, value))
    if current is not None:
        raise ICalendarError("unterminated VEVENT")
    return events


# Kept for callers that only need the date form.
__all__ = [
    "escape_text",
    "event_to_ics_lines",
    "fold_line",
    "parse_ics",
    "to_ics",
    "unescape_text",
    "unfold_lines",
]
