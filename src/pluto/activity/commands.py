from __future__ import annotations

from pluto.activity.analysis import ActivityAnalyzer
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry


def _build_analyzer() -> ActivityAnalyzer:
    return ActivityAnalyzer()


def register(registry: CommandRegistry) -> None:
    analyzer = _build_analyzer()

    def yesterday_command() -> JSONResponse:
        data = analyzer.yesterday()
        return ok(data, message="I checked yesterday's computer time.")

    def week_command() -> JSONResponse:
        data = analyzer.week()
        return ok(data, message="I summarized last week's computer time.")

    def insights_command() -> JSONResponse:
        data = analyzer.insights()
        return ok(data, message="I pulled together your activity insights.")

    registry.command("yesterday", yesterday_command, group="stats", help="Show yesterday's active and idle time.")
    registry.command("week", week_command, group="stats", help="Show the last week's activity breakdown.")
    registry.command("insights", insights_command, help="Show productivity insights from activity history.")
