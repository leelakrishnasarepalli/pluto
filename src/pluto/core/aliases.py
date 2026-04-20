from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from pluto.core.errors import ValidationError
from pluto.core.models import _serialize

_WRITE_LOCK = threading.RLock()
_ALIAS_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL)


def default_aliases_path() -> Path:
    override = os.environ.get("PLUTO_ALIASES_PATH")
    if override:
        return Path(override).expanduser()
    return Path.cwd() / "data" / "aliases.md"


@dataclass(slots=True)
class AliasDefinition:
    name: str
    target: str
    command: str
    args: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "target": self.target,
            "command": self.command,
            "args": _serialize(self.args),
            "created_at": self.created_at,
        }


class AliasManager:
    def __init__(self, path: Path | None = None) -> None:
        self.path = (path or default_aliases_path()).expanduser()
        self.legacy_path = self.path.with_suffix(".json")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_store()

    def list_aliases(self) -> list[dict[str, Any]]:
        aliases = self._read_all()
        return [aliases[key] for key in sorted(aliases)]

    def get(self, name: str) -> dict[str, Any] | None:
        return self._read_all().get(self._normalize_name(name))

    def register(self, name: str, target: str, *, registered_commands: dict[str, Any], available_workflows: list[str]) -> AliasDefinition:
        normalized_name = self._normalize_name(name)
        if not normalized_name:
            raise ValidationError("Alias name cannot be empty.")
        if normalized_name in registered_commands:
            raise ValidationError(f"Alias name '{normalized_name}' conflicts with an existing command.")

        command, args = self._resolve_target(target, registered_commands=registered_commands, available_workflows=available_workflows)
        alias = AliasDefinition(
            name=normalized_name,
            target=target.strip(),
            command=command,
            args=args,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        with _WRITE_LOCK:
            aliases = self._read_all()
            aliases[normalized_name] = alias.to_dict()
            self._write_all(aliases)
        return alias

    def resolve(self, name: str) -> dict[str, Any] | None:
        return self.get(name)

    def read_recent(self, hours: int = 24) -> list[dict[str, Any]]:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        items: list[dict[str, Any]] = []
        for alias in self.list_aliases():
            created_at = alias.get("created_at")
            if not isinstance(created_at, str):
                continue
            try:
                timestamp = datetime.fromisoformat(created_at)
            except ValueError:
                continue
            if timestamp >= cutoff:
                items.append(alias)
        return items

    def _read_all(self) -> dict[str, dict[str, Any]]:
        with _WRITE_LOCK:
            if self.path.exists():
                markdown_aliases = self._parse_markdown(self.path.read_text(encoding="utf-8"))
                if markdown_aliases:
                    return markdown_aliases
            if self.legacy_path.exists():
                return self._read_legacy_aliases()
        return {}

    def _write_all(self, aliases: dict[str, dict[str, Any]]) -> None:
        payload = self._render_markdown(aliases)
        with self.path.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()

    @staticmethod
    def _normalize_name(name: str) -> str:
        return name.strip().lower()

    @staticmethod
    def _resolve_target(
        target: str,
        *,
        registered_commands: dict[str, Any],
        available_workflows: list[str],
    ) -> tuple[str, dict[str, Any]]:
        cleaned = target.strip()
        if not cleaned:
            raise ValidationError("Alias target cannot be empty.")

        if cleaned in registered_commands:
            return cleaned, {}

        lowered = cleaned.lower()
        if lowered.startswith("run "):
            workflow_name = cleaned[4:].strip()
            if workflow_name and workflow_name in available_workflows:
                return "run", {"workflow_name": workflow_name}

        for workflow_name in available_workflows:
            if workflow_name.lower() == lowered:
                return "run", {"workflow_name": workflow_name}

        raise ValidationError(
            f"Alias target '{target}' could not be resolved to a registered command or workflow."
        )

    def _ensure_store(self) -> None:
        if self.path.exists():
            with _WRITE_LOCK:
                current = self.path.read_text(encoding="utf-8")
            markdown_aliases = self._parse_markdown(current)
            if markdown_aliases:
                return
            if self.legacy_path.exists():
                aliases = self._read_legacy_aliases()
                self._write_all(aliases)
                return
            if current.lstrip().startswith("# Pluto Aliases"):
                self._write_all(self._default_aliases())
                return
            return

        if self.legacy_path.exists():
            aliases = self._read_legacy_aliases()
            self._write_all(aliases)
            return
        self._write_all(self._default_aliases())

    def _write_header(self) -> None:
        self.path.write_text(
            "# Pluto Aliases\n\n"
            "Human-readable aliases stored in markdown.\n\n",
            encoding="utf-8",
        )

    @staticmethod
    def _parse_markdown(text: str) -> dict[str, dict[str, Any]]:
        aliases: dict[str, dict[str, Any]] = {}
        for match in _ALIAS_BLOCK_RE.finditer(text):
            try:
                payload = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                name = payload.get("name")
                if isinstance(name, str) and name.strip():
                    aliases[name.strip().lower()] = payload
        return aliases

    @staticmethod
    def _render_markdown(aliases: dict[str, dict[str, Any]]) -> str:
        lines = [
            "# Pluto Aliases",
            "",
            "Human-readable aliases stored in markdown.",
            "",
        ]
        for key in sorted(aliases):
            alias = aliases[key]
            name = alias.get("name", key)
            lines.append(f"## Alias {name}")
            lines.append("")
            lines.append(f"- target: {alias.get('target', '')}")
            lines.append(f"- command: {alias.get('command', '')}")
            lines.append(f"- created_at: {alias.get('created_at', '')}")
            lines.append("")
            lines.append("```json")
            lines.append(json.dumps(alias, indent=2, sort_keys=True, ensure_ascii=False))
            lines.append("```")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def _read_legacy_aliases(self) -> dict[str, dict[str, Any]]:
        if not self.legacy_path.exists():
            return {}
        with _WRITE_LOCK:
            raw = self.legacy_path.read_text(encoding="utf-8").strip()
        if not raw:
            return {}
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if not isinstance(payload, dict):
            return {}
        aliases: dict[str, dict[str, Any]] = {}
        for key, value in payload.items():
            if not isinstance(key, str) or not isinstance(value, dict):
                continue
            normalized = self._normalize_name(key)
            target = value.get("target", "")
            command = value.get("command", "")
            args = value.get("args", {})
            if normalized in {"clean", "cleanup"}:
                continue
            if isinstance(target, str) and "cleanup" in target.lower():
                continue
            if command == "run" and isinstance(args, dict) and str(args.get("workflow_name", "")).lower() == "cleanup":
                continue
            aliases[normalized] = value
        return aliases

    @staticmethod
    def _default_aliases() -> dict[str, dict[str, Any]]:
        created_at = datetime.now(timezone.utc).isoformat()
        defaults = [
            ("fast", "cpu", "cpu", {}),
            ("recent", "history", "history", {}),
            ("wifi", "network.wifi.status", "network.wifi.status", {}),
            ("scan", "network.wifi.list", "network.wifi.list", {}),
            ("brain", "prefs.show", "prefs.show", {}),
        ]
        return {
            name: {
                "name": name,
                "target": target,
                "command": command,
                "args": args,
                "created_at": created_at,
            }
            for name, target, command, args in defaults
        }
