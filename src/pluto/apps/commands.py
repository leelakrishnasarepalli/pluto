from __future__ import annotations

import subprocess
import sys

import typer

from pluto.core.errors import ValidationError
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ValidationError("Application controls are only available on macOS.")


def _run(command: list[str]) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    output = (result.stdout or "").strip()
    error_output = (result.stderr or "").strip()
    if result.returncode != 0:
        raise ValidationError(error_output or output or "Command failed.")
    return output


def _run_osascript(lines: list[str], args: list[str] | None = None) -> str:
    command = ["osascript"]
    for line in lines:
        command.extend(["-e", line])
    if args:
        command.extend(args)
    return _run(command)


def _normalize_app_name(app_name: str) -> str:
    cleaned = app_name.strip()
    if not cleaned:
        raise ValidationError("App name cannot be empty.")
    return cleaned


def open_app(app_name: str = typer.Argument(..., help="Application name to open.")) -> JSONResponse:
    _require_macos()
    target = _normalize_app_name(app_name)
    _run(["open", "-a", target])
    return ok(
        {
            "action": "open",
            "app": target,
        },
        message=f"I opened {target}.",
    )


def close_app(app_name: str = typer.Argument(..., help="Application name to close gracefully.")) -> JSONResponse:
    _require_macos()
    target = _normalize_app_name(app_name)
    output = _run_osascript(
        [
            "on run argv",
            "set appName to item 1 of argv",
            "if application appName is running then",
            "  tell application appName to quit",
            "  return \"quit_requested\"",
            "end if",
            "return \"not_running\"",
            "end run",
        ],
        args=[target],
    )
    was_running = output.strip() == "quit_requested"
    return ok(
        {
            "action": "close",
            "app": target,
            "was_running": was_running,
        },
        message=(
            f"I closed {target}."
            if was_running
            else f"{target} was not running, so there was nothing to close."
        ),
    )


def register(registry: CommandRegistry) -> None:
    registry.group("apps", help="Open and close local applications.")
    registry.command("open", open_app, group="apps", help="Open an app by name.")
    registry.command("close", close_app, group="apps", help="Close an app by name.")
