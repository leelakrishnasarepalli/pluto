from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from datetime import timedelta
from pathlib import Path
from typing import Any

from pluto.core.memory_summary import build_memory_snapshot
from pluto.core.models import _serialize

_WRITE_LOCK = threading.RLock()
_ENTRY_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


@dataclass(slots=True)
class MemoryEntry:
    id: str
    timestamp: str
    command: str
    args: dict[str, Any]
    summary: str
    result: dict[str, Any]
    duration_ms: float
    highlights: list[str] | None = None
    issues: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "timestamp": self.timestamp,
            "command": self.command,
            "args": _serialize(self.args),
            "summary": self.summary,
            "result": _serialize(self.result),
            "duration_ms": self.duration_ms,
            "highlights": _serialize(self.highlights or []),
            "issues": _serialize(self.issues or []),
        }


def default_memory_path() -> Path:
    override = os.environ.get("PLUTO_MEMORY_PATH")
    if override:
        return Path(override).expanduser()
    return Path.cwd() / "data" / "memory.md"


class MemoryManager:
    def __init__(self, path: Path | None = None) -> None:
        self.path = (path or default_memory_path()).expanduser()
        self.legacy_path = self.path.with_suffix(".jsonl")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_store()

    def append(self, entry: MemoryEntry) -> None:
        payload = self._render_entry(entry.to_dict())
        with _WRITE_LOCK:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()

    def read_recent(self, limit: int = 10) -> list[dict[str, Any]]:
        entries = self.read_all()
        if limit <= 0:
            return []
        return entries[-limit:][::-1]

    def read_since(self, hours: int, limit: int | None = None) -> list[dict[str, Any]]:
        if hours <= 0:
            return []
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        entries = [
            entry
            for entry in self.read_all()
            if self._parse_timestamp(entry.get("timestamp")) >= cutoff
        ]
        entries.reverse()
        if limit is not None and limit > 0:
            return entries[:limit]
        return entries

    def read_all(self) -> list[dict[str, Any]]:
        with _WRITE_LOCK:
            if self.path.exists():
                entries = self._parse_markdown(self.path.read_text(encoding="utf-8"))
                if entries:
                    return entries
            if self.legacy_path.exists():
                return self._read_legacy_entries()
        return []

    def get(self, entry_id: str) -> dict[str, Any] | None:
        for entry in reversed(self.read_all()):
            if entry.get("id") == entry_id:
                return entry
        return None

    @staticmethod
    def timestamp() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime:
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                pass
        return datetime.fromtimestamp(0, tz=timezone.utc)

    def _ensure_store(self) -> None:
        if self.path.exists():
            with _WRITE_LOCK:
                current = self.path.read_text(encoding="utf-8")
            entries = self._parse_markdown(current)
            if entries:
                if self._needs_compaction(entries):
                    self._write_markdown([self._normalize_entry(entry) for entry in entries])
                return
            if self.legacy_path.exists():
                legacy_entries = self._read_legacy_entries()
                if legacy_entries:
                    self._write_markdown([self._normalize_entry(entry) for entry in legacy_entries])
                    return
            if not current.strip():
                self._write_header()
            return

        if self.legacy_path.exists():
            legacy_entries = self._read_legacy_entries()
            if legacy_entries:
                self._write_markdown([self._normalize_entry(entry) for entry in legacy_entries])
                return
        self._write_header()

    def _write_header(self) -> None:
        self.path.write_text(
            "# Pluto Memory\n\n"
            "Append-only command memory log in markdown.\n\n",
            encoding="utf-8",
        )

    def _write_markdown(self, entries: list[dict[str, Any]]) -> None:
        payload = ["# Pluto Memory", "", "Append-only command memory log in markdown.", ""]
        for entry in entries:
            payload.append(self._render_entry(entry))
        with self.path.open("w", encoding="utf-8") as handle:
            handle.write("\n".join(payload))
            handle.write("\n")
            handle.flush()

    @staticmethod
    def _render_entry(entry: dict[str, Any]) -> str:
        header = f"## Entry {entry.get('timestamp', 'unknown')} | {entry.get('command', 'unknown')} | {entry.get('id', 'unknown')}"
        summary = entry.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            summary = "No summary recorded."
        highlights = entry.get("highlights", [])
        issues = entry.get("issues", [])
        worked = [summary.strip()]
        worked.extend(item.strip() for item in highlights if isinstance(item, str) and item.strip())
        failed = [item.strip() for item in issues if isinstance(item, str) and item.strip()]
        lines = [header, "", "- What worked:"]
        if worked:
            lines.extend(f"  - {item}" for item in worked)
        else:
            lines.append("  - Nothing notable yet.")
        lines.append("- What didn't work:")
        if failed:
            lines.extend(f"  - {item}" for item in failed)
        else:
            lines.append("  - Nothing notable.")
        lines.extend(
            [
                "",
                "```json",
                json.dumps(
                    {
                        key: entry.get(key)
                        for key in ("id", "timestamp", "command", "args", "summary", "duration_ms", "result", "highlights", "issues")
                        if key in entry
                    },
                    indent=2,
                    sort_keys=True,
                    ensure_ascii=False,
                ),
                "```",
                "",
            ]
        )
        return "\n".join(lines)

    @staticmethod
    def _needs_compaction(entries: list[dict[str, Any]]) -> bool:
        for entry in entries:
            result = entry.get("result")
            if isinstance(result, dict) and "data" in result:
                return True
            if "summary" not in entry:
                return True
        return False

    @staticmethod
    def _normalize_entry(entry: dict[str, Any]) -> dict[str, Any]:
        command = str(entry.get("command", "unknown"))
        result = entry.get("result")
        payload = result if isinstance(result, dict) else {}
        snapshot = build_memory_snapshot(command, payload)
        normalized: dict[str, Any] = {
            "id": entry.get("id", "unknown"),
            "timestamp": entry.get("timestamp", "unknown"),
            "command": command,
            "args": entry.get("args", {}),
            "summary": snapshot["summary"],
            "result": snapshot["result"],
            "duration_ms": entry.get("duration_ms", 0.0),
            "highlights": snapshot["highlights"],
            "issues": snapshot["issues"],
        }
        return normalized

    @staticmethod
    def _parse_markdown(text: str) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for match in _ENTRY_BLOCK_RE.finditer(text):
            try:
                payload = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                entries.append(payload)
        return entries

    def _read_legacy_entries(self) -> list[dict[str, Any]]:
        if not self.legacy_path.exists():
            return []
        with _WRITE_LOCK:
            lines = self.legacy_path.read_text(encoding="utf-8").splitlines()
        entries: list[dict[str, Any]] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                entries.append(payload)
        return entries
