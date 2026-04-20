from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from shutil import which
from typing import Any, Callable

from pluto.core.errors import ValidationError

_LOG_LINE_RE = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} [+-]\d{4}) "
    r"(?P<domain>\S+)\s*(?P<message>.*)$"
)
_ASSERTION_RE = re.compile(
    r"PID\s+(?P<pid>\d+)\((?P<process>[^)]+)\)\s+"
    r"(?P<action>Created|Released|TurnedOn|TimedOut|Ended|Modified)\s+"
    r"(?P<assertion>.+?)\s+"
    r'"(?P<reason>.*?)"\s+'
    r"(?P<duration>\d{2}:\d{2}:\d{2})\s+id:(?P<identifier>\S+)"
)
_START_ACTIONS = {"Created", "TurnedOn"}
_END_ACTIONS = {"Released", "TimedOut", "Ended"}


@dataclass(slots=True)
class ActivityEvent:
    timestamp: datetime
    domain: str
    action: str | None
    process: str | None
    assertion: str | None
    reason: str | None
    duration: str | None
    identifier: str | None
    raw: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "domain": self.domain,
            "action": self.action,
            "process": self.process,
            "assertion": self.assertion,
            "reason": self.reason,
            "duration": self.duration,
            "identifier": self.identifier,
            "raw": self.raw,
        }


class ActivityCollector:
    """Collect best-effort macOS activity signals."""

    def __init__(self, runner: Callable[..., Any] | None = None) -> None:
        self._runner = runner or subprocess.run

    def collect(self, lookback_days: int = 8) -> list[ActivityEvent]:
        if not isinstance(lookback_days, int) or lookback_days <= 0:
            lookback_days = 8
        cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
        raw = self._read_pmset_log()
        events: list[ActivityEvent] = []
        for line in raw.splitlines():
            parsed = self._parse_line(line)
            if parsed is None:
                continue
            if parsed.timestamp.astimezone(timezone.utc) < cutoff:
                continue
            events.append(parsed)
        events.sort(key=lambda item: item.timestamp)
        return events

    def _read_pmset_log(self) -> str:
        pmset = which("pmset") or "/usr/bin/pmset"
        command = [pmset, "-g", "log"]
        try:
            result = self._runner(command, check=False, capture_output=True, text=True)
        except (FileNotFoundError, PermissionError, OSError) as exc:
            raise ValidationError("Pluto could not read macOS power logs on this system.") from exc
        if getattr(result, "returncode", 1) != 0:
            stderr = (getattr(result, "stderr", "") or "").strip()
            stdout = (getattr(result, "stdout", "") or "").strip()
            raise ValidationError(stderr or stdout or "Pluto could not read macOS power logs on this system.")
        return getattr(result, "stdout", "") or ""

    @staticmethod
    def _parse_line(line: str) -> ActivityEvent | None:
        raw = line.rstrip()
        if not raw:
            return None
        match = _LOG_LINE_RE.match(raw)
        if not match:
            return None
        try:
            timestamp = datetime.strptime(match.group("timestamp"), "%Y-%m-%d %H:%M:%S %z")
        except ValueError:
            return None

        domain = match.group("domain")
        message = match.group("message").strip()
        if domain != "Assertions":
            return ActivityEvent(
                timestamp=timestamp,
                domain=domain,
                action=None,
                process=None,
                assertion=None,
                reason=None,
                duration=None,
                identifier=None,
                raw=raw,
            )

        assertion = _ASSERTION_RE.search(message)
        if assertion is None:
            return ActivityEvent(
                timestamp=timestamp,
                domain=domain,
                action=None,
                process=None,
                assertion=None,
                reason=None,
                duration=None,
                identifier=None,
                raw=raw,
            )

        return ActivityEvent(
            timestamp=timestamp,
            domain=domain,
            action=assertion.group("action"),
            process=assertion.group("process"),
            assertion=assertion.group("assertion"),
            reason=assertion.group("reason"),
            duration=assertion.group("duration"),
            identifier=assertion.group("identifier"),
            raw=raw,
        )


def is_start_action(action: str | None) -> bool:
    return isinstance(action, str) and action in _START_ACTIONS


def is_end_action(action: str | None) -> bool:
    return isinstance(action, str) and action in _END_ACTIONS
