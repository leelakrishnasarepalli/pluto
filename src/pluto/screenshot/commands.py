from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import typer

from pluto.core.errors import ValidationError
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry


_MODE_HELP = {
    "full": "Capture the full screen and save to file.",
    "window": "Interactively select a window and save to file.",
    "area": "Interactively select a region and save to file.",
    "clipboard": "Capture the full screen to clipboard.",
}


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ValidationError("Screenshot commands are only available on macOS.")


def _run(command: list[str]) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    output = (result.stdout or "").strip()
    error_output = (result.stderr or "").strip()
    if result.returncode != 0:
        raise ValidationError(error_output or output or "Screenshot command failed.")
    return output


def _open_path(path: Path) -> None:
    result = subprocess.run(["open", str(path)], check=False, capture_output=True, text=True)
    if result.returncode != 0:
        output = (result.stderr or result.stdout or "").strip()
        raise ValidationError(output or f"Failed to open screenshot at {path}.")


def _default_output_path() -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return (Path.home() / "Desktop" / f"Pluto-Screenshot-{timestamp}.png").expanduser()


def _normalize_mode(mode: str) -> str:
    if not isinstance(mode, str):
        normalized = "full"
    else:
        normalized = mode.strip().lower()
    if normalized not in _MODE_HELP:
        raise ValidationError(f"Unsupported screenshot mode '{mode}'.")
    return normalized


def take_screenshot(
    mode: str = typer.Option("full", "--mode", help="full | window | area | clipboard"),
    path: Path | None = typer.Option(None, "--path", help="Output file path for non-clipboard captures."),
    open_after_save: bool = typer.Option(
        True,
        "--open/--no-open",
        help="Open the saved screenshot after capture (non-clipboard modes).",
    ),
) -> JSONResponse:
    _require_macos()
    selected_mode = _normalize_mode(mode)
    output_path = None
    if selected_mode != "clipboard":
        output_path = path.expanduser() if isinstance(path, Path) else _default_output_path()

    if selected_mode == "full":
        _run(["screencapture", "-x", str(output_path)])
    elif selected_mode == "window":
        _run(["screencapture", "-x", "-w", str(output_path)])
    elif selected_mode == "area":
        _run(["screencapture", "-x", "-i", str(output_path)])
    elif selected_mode == "clipboard":
        _run(["screencapture", "-x", "-c"])

    payload: dict[str, Any] = {
        "mode": selected_mode,
        "description": _MODE_HELP[selected_mode],
    }
    opened = False
    if output_path is not None:
        payload["output_path"] = output_path
        if open_after_save:
            _open_path(output_path)
            opened = True
        payload["opened"] = opened

    if selected_mode == "clipboard":
        message = "I captured a screenshot to your clipboard."
    elif opened:
        message = f"I captured a screenshot to {output_path} and opened it."
    else:
        message = f"I captured a screenshot to {output_path}."
    return ok(payload, message=message)


def screenshot_options() -> JSONResponse:
    return ok(
        {
            "options": [{"mode": mode, "description": description} for mode, description in _MODE_HELP.items()],
        },
        message="Here are the available screenshot options.",
    )


def register(registry: CommandRegistry) -> None:
    registry.group("screenshot", help="Take macOS screenshots with mode options.")
    registry.command("take", take_screenshot, group="screenshot", help="Take a screenshot.")
    registry.command("options", screenshot_options, group="screenshot", help="Show screenshot capture modes.")
