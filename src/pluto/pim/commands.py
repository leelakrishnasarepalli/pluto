from __future__ import annotations

import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from typing import Any

import typer

from pluto.core.errors import ValidationError
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry

_AGENDA_LINE_SEPARATOR = "||PLUTO-LINE||"
_AGENDA_FIELD_SEPARATOR = "\t"


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ValidationError("Calendar, reminders, alarms, and notes are only available on macOS.")


def _run(command: list[str]) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    output = (result.stdout or "").strip()
    error_output = (result.stderr or "").strip()
    if result.returncode != 0:
        raise ValidationError(error_output or output or "Automation command failed.")
    return output


def _run_osascript(lines: list[str], args: list[str]) -> str:
    command = ["osascript"]
    for line in lines:
        command.extend(["-e", line])
    command.extend(args)
    return _run(command)


def _ensure_text(name: str, value: str) -> str:
    cleaned = value.strip() if isinstance(value, str) else ""
    if not cleaned:
        raise ValidationError(f"{name} cannot be empty.")
    return cleaned


def _coerce_text(value: object, default: str = "") -> str:
    if isinstance(value, str):
        return value
    return default


def _coerce_int(value: object, default: int) -> int:
    if isinstance(value, int):
        return value
    return default


def _normalize_when_text(when_text: str) -> str:
    cleaned = when_text.strip()
    if not cleaned:
        return cleaned

    lowered = cleaned.lower()
    now = datetime.now()

    absolute = _parse_time_phrase(cleaned, reference=now)
    if absolute is not None:
        return absolute

    if lowered.startswith("tomorrow"):
        base = now + timedelta(days=1)
        tail = cleaned[len("tomorrow") :].strip()
        return _format_with_time(base, tail)
    if lowered.startswith("today"):
        base = now
        tail = cleaned[len("today") :].strip()
        return _format_with_time(base, tail)
    if lowered.startswith("tonight"):
        base = now
        tail = cleaned[len("tonight") :].strip() or "9:00 PM"
        return _format_with_time(base, tail)
    return cleaned


def _parse_time_phrase(value: str, *, reference: datetime) -> str | None:
    lowered = value.strip().lower()
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", lowered)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or "0")
    suffix = match.group(3)
    if hour < 1 or hour > 12 or minute < 0 or minute > 59:
        return None
    if suffix == "pm" and hour != 12:
        hour += 12
    if suffix == "am" and hour == 12:
        hour = 0
    normalized = reference.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return normalized.strftime("%B %d, %Y %I:%M %p")


def _format_with_time(base_date: datetime, time_part: str) -> str:
    parsed = _parse_time_phrase(time_part.strip(), reference=base_date) if time_part.strip() else None
    if parsed is not None:
        return parsed
    normalized = base_date.replace(hour=9, minute=0, second=0, microsecond=0)
    return normalized.strftime("%B %d, %Y %I:%M %p")


def _window_bounds(window: str) -> tuple[datetime, datetime]:
    normalized = (window or "today").strip().lower()
    if normalized != "today":
        raise ValidationError("Only '--window today' is supported right now.")
    now = datetime.now()
    end = now.replace(hour=23, minute=59, second=59, microsecond=0)
    return now, end


def _parse_calendar_datetime(value: str) -> datetime | None:
    text = value.strip()
    if not text:
        return None
    formats = (
        "%A, %B %d, %Y at %I:%M:%S %p",
        "%A, %B %d, %Y at %I:%M %p",
        "%B %d, %Y at %I:%M:%S %p",
        "%B %d, %Y at %I:%M %p",
    )
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_agenda_output(raw: str) -> list[dict[str, Any]]:
    def clean(value: str) -> str:
        normalized = value.replace("\r", " ").replace("\n", " ").replace("\t", " ")
        return normalized.replace(_AGENDA_LINE_SEPARATOR, " ").strip()

    rows: list[dict[str, Any]] = []
    cleaned = raw.strip()
    if not cleaned:
        return rows
    for line in cleaned.split(_AGENDA_LINE_SEPARATOR):
        parts = [clean(part) for part in line.split(_AGENDA_FIELD_SEPARATOR)]
        if len(parts) < 7:
            continue
        event = {
            "event_id": parts[0] or None,
            "title": parts[1] or "Untitled Event",
            "start": parts[2] or "",
            "end": parts[3] or "",
            "calendar": parts[4] or "",
            "location": parts[5] or "",
            "notes": parts[6] or "",
        }
        rows.append(event)

    rows.sort(key=lambda item: _parse_calendar_datetime(str(item.get("start") or "")) or datetime.max)
    return rows


def _load_calendar_events(window: str = "today", limit: int = 25) -> list[dict[str, Any]]:
    start, end = _window_bounds(window)
    output = _run_osascript(
        [
            "on run argv",
            "set lineSep to item 1 of argv",
            "set fieldSep to item 2 of argv",
            "set outputLines to {}",
            "tell application \"Calendar\"",
            "repeat with cal in calendars",
            "set calName to (name of cal) as text",
            "set calEvents to (every event of cal)",
            "repeat with evt in calEvents",
            "set titleText to (summary of evt) as text",
            "set startValue to (start date of evt) as text",
            "set endValue to (end date of evt) as text",
            "set locationText to \"\"",
            "try",
            "set locationText to (location of evt) as text",
            "end try",
            "set uidText to \"\"",
            "try",
            "set uidText to (uid of evt) as text",
            "end try",
            "set eventLine to uidText & fieldSep & titleText & fieldSep & startValue & fieldSep & endValue & fieldSep & calName & fieldSep & locationText & fieldSep & \"\"",
            "copy eventLine to end of outputLines",
            "end repeat",
            "end repeat",
            "end tell",
            "if (count of outputLines) is 0 then",
            "return \"\"",
            "end if",
            "set AppleScript's text item delimiters to lineSep",
            "set rendered to outputLines as text",
            "set AppleScript's text item delimiters to \"\"",
            "return rendered",
            "end run",
        ],
        args=[
            _AGENDA_LINE_SEPARATOR,
            _AGENDA_FIELD_SEPARATOR,
        ],
    )
    events = _parse_agenda_output(output)
    filtered: list[dict[str, Any]] = []
    for event in events:
        start_dt = _parse_calendar_datetime(str(event.get("start") or ""))
        if start_dt is None:
            continue
        if start_dt < start or start_dt > end:
            continue
        filtered.append(event)
    if not isinstance(limit, int) or limit <= 0:
        limit = 25
    return filtered[:limit]


def _select_earliest_upcoming(events: list[dict[str, Any]], *, now: datetime | None = None) -> tuple[dict[str, Any] | None, datetime | None]:
    reference = now or datetime.now()
    candidate: tuple[dict[str, Any], datetime] | None = None
    for event in events:
        start_raw = str(event.get("start") or "")
        start_dt = _parse_calendar_datetime(start_raw)
        if start_dt is None or start_dt < reference:
            continue
        if candidate is None or start_dt < candidate[1]:
            candidate = (event, start_dt)
    if candidate is None:
        return None, None
    return candidate[0], candidate[1]


def calendar_agenda(
    window: str = typer.Option("today", "--window", help="Agenda window (currently only: today)."),
    limit: int = typer.Option(25, "--limit", min=1, max=100, help="Maximum number of agenda events."),
) -> JSONResponse:
    _require_macos()
    events = _load_calendar_events(window=window, limit=limit)
    if not events:
        return ok(
            {
                "entity": "calendar_agenda",
                "window": window,
                "count": 0,
                "events": [],
            },
            message="You have no more calendar events for today.",
        )
    next_event = events[0]
    return ok(
        {
            "entity": "calendar_agenda",
            "window": window,
            "count": len(events),
            "events": events,
            "next_event": next_event,
        },
        message=f"You have {len(events)} events left today. Next: {next_event.get('title')} at {next_event.get('start')}.",
    )


def meeting_guard(
    lead_minutes: int = typer.Option(5, "--lead-minutes", min=0, max=120, help="Open app this many minutes before meeting."),
    app_name: str = typer.Option("zoom.us", "--app-name", help="App name to open before the meeting."),
    max_wait_minutes: int = typer.Option(720, "--max-wait-minutes", min=0, max=1440, help="Fail if waiting time exceeds this limit."),
) -> JSONResponse:
    _require_macos()
    target_app = _ensure_text("app_name", app_name)
    events = _load_calendar_events(window="today", limit=100)
    event, start_dt = _select_earliest_upcoming(events)
    if event is None or start_dt is None:
        return ok(
            {
                "entity": "meeting_guard",
                "action": "skipped",
                "reason": "no_upcoming_events",
                "lead_minutes": lead_minutes,
                "app_name": target_app,
                "event": None,
            },
            message="I couldn’t find an upcoming meeting today, so I didn’t open Zoom.",
        )

    now = datetime.now()
    trigger_at = start_dt - timedelta(minutes=lead_minutes)
    wait_seconds = max(0, int((trigger_at - now).total_seconds()))
    wait_minutes = wait_seconds / 60.0
    if max_wait_minutes >= 0 and wait_minutes > max_wait_minutes:
        raise ValidationError(
            f"Next meeting is too far away ({wait_minutes:.1f} minutes). Increase --max-wait-minutes to continue."
        )

    if wait_seconds > 0:
        time.sleep(wait_seconds)

    _run(["open", "-a", target_app])
    mode = "waited_then_opened" if wait_seconds > 0 else "opened_immediately"
    return ok(
        {
            "entity": "meeting_guard",
            "action": mode,
            "lead_minutes": lead_minutes,
            "waited_seconds": wait_seconds,
            "app_name": target_app,
            "meeting": event,
            "meeting_start": start_dt.strftime("%B %d, %Y %I:%M %p"),
            "trigger_at": trigger_at.strftime("%B %d, %Y %I:%M %p"),
        },
        message=(
            f"I opened {target_app} for '{event.get('title')}' scheduled at {event.get('start')}."
            if wait_seconds <= 0
            else f"I waited {wait_seconds} seconds, then opened {target_app} for '{event.get('title')}'."
        ),
    )


def calendar_add(
    title: str = typer.Option(..., "--title", help="Calendar event title."),
    when: str = typer.Option(..., "--when", help="Natural language date/time, for example: tomorrow 6pm."),
    duration_min: int = typer.Option(30, "--duration-min", min=1, max=1440, help="Event duration in minutes."),
    notes: str = typer.Option("", "--notes", help="Optional event notes."),
) -> JSONResponse:
    _require_macos()
    clean_title = _ensure_text("title", title)
    clean_when = _ensure_text("when", when)
    normalized_when = _normalize_when_text(clean_when)
    clean_duration = _coerce_int(duration_min, default=30)
    if clean_duration < 1:
        clean_duration = 1
    if clean_duration > 1440:
        clean_duration = 1440
    clean_notes = _coerce_text(notes, default="").strip()
    script_output = _run_osascript(
        [
            "on run argv",
            "set eventTitle to item 1 of argv",
            "set whenText to item 2 of argv",
            "set durationMinutes to (item 3 of argv) as integer",
            "set notesText to item 4 of argv",
            "set startDate to date whenText",
            "set endDate to startDate + (durationMinutes * minutes)",
            "tell application \"Calendar\"",
            "if (count of calendars) is 0 then",
            "  make new calendar with properties {name:\"Pluto\"}",
            "end if",
            "set targetCalendar to first calendar",
            "set newEvent to make new event at end of events of targetCalendar with properties {summary:eventTitle, start date:startDate, end date:endDate}",
            "if notesText is not \"\" then",
            "  set description of newEvent to notesText",
            "end if",
            "return uid of newEvent",
            "end tell",
            "end run",
        ],
        args=[clean_title, normalized_when, str(clean_duration), clean_notes],
    )
    event_id = script_output.strip()
    return ok(
        {
            "entity": "calendar_event",
            "title": clean_title,
            "when": normalized_when,
            "duration_min": clean_duration,
            "notes": clean_notes or None,
            "event_id": event_id or None,
        },
        message=f"I added the calendar event '{clean_title}'.",
    )


def reminder_add(
    title: str = typer.Option(..., "--title", help="Reminder title."),
    when: str = typer.Option(..., "--when", help="Natural language date/time, for example: tomorrow 6pm."),
    notes: str = typer.Option("", "--notes", help="Optional reminder notes."),
) -> JSONResponse:
    _require_macos()
    clean_title = _ensure_text("title", title)
    clean_when = _ensure_text("when", when)
    normalized_when = _normalize_when_text(clean_when)
    clean_notes = _coerce_text(notes, default="").strip()
    script_output = _run_osascript(
        [
            "on run argv",
            "set reminderTitle to item 1 of argv",
            "set whenText to item 2 of argv",
            "set notesText to item 3 of argv",
            "set remindDate to date whenText",
            "tell application \"Reminders\"",
            "if (count of lists) is 0 then",
            "  make new list with properties {name:\"Pluto\"}",
            "end if",
            "set targetList to first list",
            "set newReminder to make new reminder at end of reminders of targetList with properties {name:reminderTitle}",
            "try",
            "  set due date of newReminder to remindDate",
            "on error",
            "  try",
            "    set remind me date of newReminder to remindDate",
            "  end try",
            "end try",
            "if notesText is not \"\" then",
            "  set body of newReminder to notesText",
            "end if",
            "return id of newReminder",
            "end tell",
            "end run",
        ],
        args=[clean_title, normalized_when, clean_notes],
    )
    reminder_id = script_output.strip()
    return ok(
        {
            "entity": "reminder",
            "title": clean_title,
            "when": normalized_when,
            "notes": clean_notes or None,
            "reminder_id": reminder_id or None,
        },
        message=f"I added the reminder '{clean_title}'.",
    )


def alarm_set(
    title: str = typer.Option("Alarm", "--title", help="Alarm title."),
    when: str = typer.Option(..., "--when", help="Natural language date/time, for example: tomorrow 6pm."),
) -> JSONResponse:
    clean_title = _coerce_text(title, default="Alarm").strip() or "Alarm"
    response = reminder_add(title=clean_title, when=when, notes="Alarm created by Pluto.")
    data = response.data if isinstance(response.data, dict) else {}
    data["entity"] = "alarm"
    return ok(data, message=f"I set the alarm '{clean_title}'.")


def note_add(
    title: str = typer.Option(..., "--title", help="Note title."),
    body: str = typer.Option(..., "--body", help="Note content."),
) -> JSONResponse:
    _require_macos()
    clean_title = _ensure_text("title", title)
    clean_body = _ensure_text("body", body)
    script_output = _run_osascript(
        [
            "on run argv",
            "set noteTitle to item 1 of argv",
            "set noteBody to item 2 of argv",
            "set rendered to noteTitle & return & return & noteBody",
            "tell application \"Notes\"",
            "if (count of folders) is 0 then",
            "  make new folder with properties {name:\"Notes\"}",
            "end if",
            "set targetFolder to first folder",
            "set newNote to make new note at targetFolder with properties {body:rendered}",
            "return id of newNote",
            "end tell",
            "end run",
        ],
        args=[clean_title, clean_body],
    )
    note_id = script_output.strip()
    return ok(
        {
            "entity": "note",
            "title": clean_title,
            "body": clean_body,
            "note_id": note_id or None,
        },
        message=f"I added the note '{clean_title}'.",
    )


def register(registry: CommandRegistry) -> None:
    registry.group("pim", help="Personal information commands: calendar, reminders, alarms, notes.")
    registry.command("calendar-agenda", calendar_agenda, group="pim", help="Show upcoming calendar events.")
    registry.command("meeting-guard", meeting_guard, group="pim", help="Open an app shortly before the next meeting.")
    registry.command("calendar-add", calendar_add, group="pim", help="Add a Calendar event.")
    registry.command("reminder-add", reminder_add, group="pim", help="Add a Reminder.")
    registry.command("alarm-set", alarm_set, group="pim", help="Set an alarm (as a dated reminder).")
    registry.command("note-add", note_add, group="pim", help="Add a note to Apple Notes.")
