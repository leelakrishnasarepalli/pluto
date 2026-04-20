from __future__ import annotations

from datetime import datetime, timedelta

from pluto.pim import commands as pim_commands


def test_reminder_add_uses_robust_due_date_assignment(monkeypatch) -> None:
    captured: dict[str, object] = {}

    monkeypatch.setattr(pim_commands, "_require_macos", lambda: None)

    def fake_run_osascript(lines, args):
        captured["lines"] = lines
        captured["args"] = args
        return "reminder-id-123"

    monkeypatch.setattr(pim_commands, "_run_osascript", fake_run_osascript)

    response = pim_commands.reminder_add(title="pay rent", when="tomorrow 9am")

    assert response.status.value == "ok"
    lines = captured["lines"]
    assert "set newReminder to make new reminder at end of reminders of targetList with properties {name:reminderTitle}" in lines
    assert "  set due date of newReminder to remindDate" in lines
    assert "    set remind me date of newReminder to remindDate" in lines


def test_calendar_agenda_parses_events(monkeypatch) -> None:
    monkeypatch.setattr(pim_commands, "_require_macos", lambda: None)
    line_sep = pim_commands._AGENDA_LINE_SEPARATOR
    field_sep = pim_commands._AGENDA_FIELD_SEPARATOR
    raw = line_sep.join(
        [
            field_sep.join(
                [
                    "evt-1",
                    "Team Sync",
                    "Sunday, April 19, 2026 at 10:00:00 AM",
                    "Sunday, April 19, 2026 at 10:30:00 AM",
                    "Work",
                    "Room A",
                    "Bring notes",
                ]
            ),
            field_sep.join(
                [
                    "evt-2",
                    "Design Review",
                    "Sunday, April 19, 2026 at 11:00:00 AM",
                    "Sunday, April 19, 2026 at 11:30:00 AM",
                    "Work",
                    "",
                    "",
                ]
            ),
        ]
    )
    monkeypatch.setattr(pim_commands, "_run_osascript", lambda *_args, **_kwargs: raw)

    response = pim_commands.calendar_agenda(window="today", limit=10)

    assert response.status.value == "ok"
    assert isinstance(response.data, dict)
    assert response.data["count"] == 2
    assert response.data["events"][0]["title"] == "Team Sync"


def test_meeting_guard_waits_then_opens_app(monkeypatch) -> None:
    monkeypatch.setattr(pim_commands, "_require_macos", lambda: None)
    now = datetime.now()
    meeting_time = now + timedelta(minutes=6)
    event = {
        "event_id": "evt-zoom",
        "title": "Customer Call",
        "start": meeting_time.strftime("%A, %B %d, %Y at %I:%M:%S %p"),
        "end": (meeting_time + timedelta(minutes=30)).strftime("%A, %B %d, %Y at %I:%M:%S %p"),
        "calendar": "Work",
        "location": "",
        "notes": "",
    }
    monkeypatch.setattr(pim_commands, "_load_calendar_events", lambda **_kwargs: [event])
    sleeps: list[int] = []
    monkeypatch.setattr(pim_commands.time, "sleep", lambda seconds: sleeps.append(int(seconds)))
    commands: list[list[str]] = []
    monkeypatch.setattr(pim_commands, "_run", lambda command: commands.append(command) or "")

    response = pim_commands.meeting_guard(lead_minutes=5, app_name="zoom.us", max_wait_minutes=30)

    assert response.status.value == "ok"
    assert isinstance(response.data, dict)
    assert response.data["app_name"] == "zoom.us"
    assert commands and commands[0][:3] == ["open", "-a", "zoom.us"]
    assert sleeps


def test_meeting_guard_skips_when_no_upcoming_meetings(monkeypatch) -> None:
    monkeypatch.setattr(pim_commands, "_require_macos", lambda: None)
    monkeypatch.setattr(pim_commands, "_load_calendar_events", lambda **_kwargs: [])

    response = pim_commands.meeting_guard(lead_minutes=5, app_name="zoom.us", max_wait_minutes=30)

    assert response.status.value == "ok"
    assert isinstance(response.data, dict)
    assert response.data["action"] == "skipped"
    assert response.data["reason"] == "no_upcoming_events"
