from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import click


def default_welcome_state_path() -> Path:
    override = os.environ.get("PLUTO_WELCOME_STATE_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".pluto" / "welcome.json"


@dataclass(slots=True)
class WelcomeState:
    seen: bool
    first_seen_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seen": self.seen,
            "first_seen_at": self.first_seen_at,
        }


class WelcomeStateManager:
    def __init__(self, path: Path | None = None) -> None:
        self.path = (path or default_welcome_state_path()).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def is_first_run(self) -> bool:
        return not self._read_state().seen

    def mark_seen(self) -> None:
        state = WelcomeState(seen=True, first_seen_at=self._read_state().first_seen_at or self._timestamp())
        self._write_state(state)

    def consume_first_run(self) -> bool:
        if self.is_first_run():
            self.mark_seen()
            return True
        return False

    def _read_state(self) -> WelcomeState:
        if not self.path.exists():
            return WelcomeState(seen=False)
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return WelcomeState(seen=False)
        if not isinstance(payload, dict):
            return WelcomeState(seen=False)
        seen = bool(payload.get("seen", False))
        first_seen_at = payload.get("first_seen_at")
        if first_seen_at is not None and not isinstance(first_seen_at, str):
            first_seen_at = None
        return WelcomeState(seen=seen, first_seen_at=first_seen_at)

    def _write_state(self, state: WelcomeState) -> None:
        payload = json.dumps(state.to_dict(), indent=2, sort_keys=True, ensure_ascii=False)
        self.path.write_text(payload + "\n", encoding="utf-8")

    @staticmethod
    def _timestamp() -> str:
        return datetime.now(timezone.utc).isoformat()


_PLANET_ART = "\n".join(
    [
        "  ____   _       _    _   _______   _____   ",
        " |  _ \\ | |     | |  | | |__   __| |  __ \\  ",
        " | |_) || |     | |  | |    | |    | |__) | ",
        " |  __/ | |     | |  | |    | |    |  ___/  ",
        " | |    | |____ | |__| |    | |    | |      ",
        " |_|    |______| \\____/     |_|    |_|      ",
        "                                             ",
        "        Pluto, system assistant by Leela      ",
        "        Warm. Proactive. Memory-aware.        ",
    ]
)

_SMALL_PLANET_ART = "\n".join(
    [
        "  ____   _       _    _  _____ ",
        " |  _ \\ | |     | |  | ||  __ \\",
        " | |_) || |     | |  | || |__) |",
        " |  __/ | |     | |  | ||  ___/ ",
        " | |    | |____ | |__| || |     ",
        " |_|    |______| \\____/ |_|     ",
    ]
)


def build_welcome_screen(*, help_text: str, first_run: bool) -> str:
    payload = build_intro_payload(first_run=first_run)
    return "\n".join(
        [
            payload["diagram"].strip("\n"),
            help_text,
        ]
    )


def build_intro_payload(*, first_run: bool) -> dict[str, Any]:
    return {
        "summary": "Warm, conversational partner for system insight, memory, and action. Use `pluto shell` for a persistent session.",
        "diagram": _PLANET_ART if first_run else _SMALL_PLANET_ART,
    }


def _styled_section(title: str) -> str:
    return click.style(title, fg="magenta", bold=True)
