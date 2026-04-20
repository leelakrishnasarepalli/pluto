from __future__ import annotations

from pathlib import Path

from pluto.ai.planner import Action, ActionPlan, AgentContext, Planner
from pluto.urls.commands import _parse_url_markdown


class _StubLlm:
    name = "stub"


def _context(commands: list[str]) -> AgentContext:
    return AgentContext(
        recent_memory=[],
        recent_usage={},
        preferences="",
        available_commands=commands,
        available_workflows=[],
        available_aliases=[],
    )


def test_url_markdown_parses_aliases_and_issues(tmp_path: Path) -> None:
    path = tmp_path / "url.md"
    path.write_text(
        "# aliases\n"
        "- docs: https://example.com/docs\n"
        "- bad line without colon\n"
        "- mail: https://mail.example.com\n",
        encoding="utf-8",
    )

    aliases, issues = _parse_url_markdown(path)

    assert aliases["docs"] == "https://example.com/docs"
    assert aliases["mail"] == "https://mail.example.com"
    assert any("malformed entry" in issue for issue in issues)


def test_planner_routes_open_chrome_alias_to_urls_open() -> None:
    planner = Planner(_StubLlm())
    context = _context(["urls.open", "apps.open", "files.open"])

    plan = planner._heuristic_plan("open chrome with alias docs", context)

    first = plan.actions[0]
    assert first.command == "urls.open"
    assert first.args["alias"] == "docs"
    assert all(action.command != "apps.open" for action in plan.actions)
    assert all(action.command != "files.open" for action in plan.actions)


def test_planner_routes_screenshot_options_without_taking_capture() -> None:
    planner = Planner(_StubLlm())
    context = _context(["screenshot.options", "screenshot.take"])

    plan = planner._heuristic_plan("show screenshot options", context)

    assert any(action.command == "screenshot.options" for action in plan.actions)
    assert all(action.command != "screenshot.take" for action in plan.actions)


def test_planner_routes_open_the_calendar_app_to_apps_open() -> None:
    planner = Planner(_StubLlm())
    context = _context(["apps.open", "version"])

    plan = planner._heuristic_plan("open the calendar app", context)

    first = plan.actions[0]
    assert first.command == "apps.open"
    assert first.args["app_name"] == "Calendar"


def test_planner_routes_reminder_with_title_and_when() -> None:
    planner = Planner(_StubLlm())
    context = _context(["pim.reminder-add"])

    plan = planner._heuristic_plan('remind me to "pay rent" "tomorrow 9am"', context)

    first = plan.actions[0]
    assert first.command == "pim.reminder-add"
    assert first.args["title"] == "pay rent"
    assert first.args["when"] == "tomorrow 9am"


def test_planner_routes_create_reminder_phrase() -> None:
    planner = Planner(_StubLlm())
    context = _context(["pim.reminder-add"])

    plan = planner._heuristic_plan("create a reminder to pay rent tomorrow 9am", context)

    first = plan.actions[0]
    assert first.command == "pim.reminder-add"


def test_planner_routes_wake_me_phrase_to_alarm() -> None:
    planner = Planner(_StubLlm())
    context = _context(["pim.alarm-set"])

    plan = planner._heuristic_plan("wake me tomorrow 7am", context)

    first = plan.actions[0]
    assert first.command == "pim.alarm-set"


def test_planner_routes_calendar_agenda_query() -> None:
    planner = Planner(_StubLlm())
    context = _context(["pim.calendar-agenda", "version"])

    plan = planner._heuristic_plan("what's on my calendar today", context)

    first = plan.actions[0]
    assert first.command == "pim.calendar-agenda"
    assert first.args["window"] == "today"


def test_planner_routes_close_notes_app_to_apps_close() -> None:
    planner = Planner(_StubLlm())
    context = _context(["apps.close", "version"])

    plan = planner._heuristic_plan("close notes app", context)

    first = plan.actions[0]
    assert first.command == "apps.close"
    assert first.args["app_name"] == "Notes"


def test_planner_routes_zoom_meeting_guard_query() -> None:
    planner = Planner(_StubLlm())
    context = _context(["pim.meeting-guard"])

    plan = planner._heuristic_plan("open zoom 5 minutes before meeting", context)

    first = plan.actions[0]
    assert first.command == "pim.meeting-guard"
    assert first.args["lead_minutes"] == 5
    assert first.args["app_name"] == "zoom.us"


def test_planner_routes_combined_calendar_and_zoom_query_in_order() -> None:
    planner = Planner(_StubLlm())
    context = _context(["pim.calendar-agenda", "pim.meeting-guard"])

    plan = planner._heuristic_plan(
        "what is on my calendar today and open zoom 5 minutes before the meeting",
        context,
    )

    commands = [action.command for action in plan.actions]
    assert commands[:2] == ["pim.calendar-agenda", "pim.meeting-guard"]


def test_fallback_summary_for_meeting_flow_has_details_then_waiting_mode() -> None:
    plan = ActionPlan(actions=[Action(command="pim.calendar-agenda", args={})], source="heuristic", rationale="fallback")
    executed_steps = [
        {
            "command": "pim.calendar-agenda",
            "result": {
                "data": {
                    "next_event": {
                        "title": "Team Sync",
                        "start": "Sunday, April 19, 2026 at 10:00:00 AM",
                        "location": "Room A",
                    }
                }
            },
        },
        {
            "command": "pim.meeting-guard",
            "result": {"data": {"action": "waited_then_opened"}},
        },
    ]

    summary = Planner._fallback_summary(plan, executed_steps)

    assert "Your next meeting is 'Team Sync'" in summary
    assert "I am going into waiting mode and will open Zoom 5 minutes before the meeting." in summary
    assert "I can keep going" not in summary


def test_planner_routes_preferences_recall_to_summary_show() -> None:
    planner = Planner(_StubLlm())
    context = _context(["prefs.show", "prefs.analyze"])

    plan = planner._heuristic_plan("what preferences do you know about me?", context)

    first = plan.actions[0]
    assert first.command == "prefs.show"
    assert first.args["summary"] is True


def test_planner_routes_preferences_specific_question_to_analyze_with_question() -> None:
    planner = Planner(_StubLlm())
    context = _context(["prefs.show", "prefs.analyze"])

    query = "check my prefs if I drink diet coke"
    plan = planner._heuristic_plan(query, context)

    first = plan.actions[0]
    assert first.command == "prefs.analyze"
    assert first.args["question"] == query


def test_planner_routes_command_usage_question_to_preferences_analyze() -> None:
    planner = Planner(_StubLlm())
    context = _context(["prefs.analyze", "history", "version"])

    query = "how many times did I use ask command"
    plan = planner._heuristic_plan(query, context)

    first = plan.actions[0]
    assert first.command == "prefs.analyze"
    assert first.args["question"] == query


def test_planner_routes_disk_directory_breakdown_phrase_to_storage_breakdown() -> None:
    planner = Planner(_StubLlm())
    context = _context(["disk", "storage.breakdown"])

    plan = planner._heuristic_plan("show breakdown of disk and directory usage", context)

    first = plan.actions[0]
    assert first.command == "storage.breakdown"
    assert all(action.command != "disk" for action in plan.actions)
