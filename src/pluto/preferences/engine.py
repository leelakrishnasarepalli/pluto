from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pluto.memory.manager import MemoryManager
from pluto.preferences.analyzer import PreferenceAnalysis, PreferenceContentAnalysis, analyze_entries, analyze_preferences_content

_PREFERENCES_LOCK = threading.RLock()


def default_preferences_path() -> Path:
    return Path.cwd() / "data" / "preferences.md"


@dataclass(slots=True)
class PreferencesEngine:
    path: Path
    memory: MemoryManager

    def __init__(self, path: Path | None = None, memory: MemoryManager | None = None) -> None:
        self.path = (path or default_preferences_path()).expanduser()
        self.memory = memory or MemoryManager()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_store()

    def read_text(self) -> str:
        with _PREFERENCES_LOCK:
            return self.path.read_text(encoding="utf-8")

    def append_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        block = cleaned if cleaned.startswith(("-", "#")) else f"- {cleaned}"
        payload = f"\n## Notes\n\n{block}\n"
        with _PREFERENCES_LOCK:
            current = self.path.read_text(encoding="utf-8")
            if "## Learned Patterns" in current:
                prefix, suffix = current.split("## Learned Patterns", maxsplit=1)
                prefix = prefix.rstrip()
                updated = "\n".join(
                    part
                    for part in (
                        prefix,
                        "",
                        payload.strip(),
                        "",
                        "## Learned Patterns" + suffix.lstrip(),
                    )
                    if part
                ).rstrip() + "\n"
                self.path.write_text(updated, encoding="utf-8")
                return
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(payload)

    def append_analysis(self, analysis: PreferenceAnalysis) -> None:
        with _PREFERENCES_LOCK:
            current = self.path.read_text(encoding="utf-8")
            rewritten = self._rewrite_learned_patterns(current, analysis)
            self.path.write_text(rewritten, encoding="utf-8")

    def analyze_memory(self) -> PreferenceAnalysis:
        entries = self.memory.read_all()
        return analyze_entries(entries)

    def analyze_content(self) -> PreferenceContentAnalysis:
        return analyze_preferences_content(self.read_text())

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "content": self.read_text(),
        }

    def _ensure_store(self) -> None:
        if not self.path.exists():
            self.path.write_text(self._default_content(), encoding="utf-8")
            return

        with _PREFERENCES_LOCK:
            current = self.path.read_text(encoding="utf-8")
        if "# Pluto Soul" in current:
            return

        combined = self._default_content() + "\n" + current.lstrip()
        with _PREFERENCES_LOCK:
            self.path.write_text(combined, encoding="utf-8")

    def _rewrite_learned_patterns(self, current: str, analysis: PreferenceAnalysis) -> str:
        if "## Learned Patterns" in current:
            prefix, _ = current.split("## Learned Patterns", maxsplit=1)
            prefix = prefix.rstrip()
        else:
            prefix = current.rstrip()

        learned_patterns = self._format_learned_patterns(analysis)
        sections = [prefix, "", learned_patterns.strip()]
        return "\n".join(part for part in sections if part).rstrip() + "\n"

    @staticmethod
    def _format_learned_patterns(analysis: PreferenceAnalysis) -> str:
        repeated_commands = sorted(
            analysis.command_counts.items(),
            key=lambda item: item[1],
            reverse=True,
        )[:8]
        frequent_paths = sorted(
            analysis.path_counts.items(),
            key=lambda item: item[1],
            reverse=True,
        )[:8]
        common_workflows = sorted(
            analysis.workflow_counts.items(),
            key=lambda item: item[1],
            reverse=True,
        )[:8]
        time_windows = PreferencesEngine._collect_time_window_insights(analysis.insights)

        lines = [
            "## Learned Patterns",
            "",
            "Pluto keeps these patterns live and updates them as usage changes.",
            "",
            "### Repeated Commands",
        ]
        if repeated_commands:
            lines.extend(f"- {command} ({count} times)" for command, count in repeated_commands)
        else:
            lines.append("- No strong command repeats yet.")

        lines.extend(["", "### Frequent Paths"])
        if frequent_paths:
            lines.extend(f"- {path} ({count} uses)" for path, count in frequent_paths)
        else:
            lines.append("- No strong file path patterns yet.")

        lines.extend(["", "### Common Workflows"])
        if common_workflows:
            lines.extend(f"- {workflow} ({count} times)" for workflow, count in common_workflows)
        else:
            lines.append("- No strong workflows yet.")

        lines.extend(["", "### Time Windows"])
        if time_windows:
            lines.extend(f"- {item}" for item in time_windows)
        else:
            lines.append("- No clear time windows yet.")

        return "\n".join(lines)

    @staticmethod
    def _collect_time_window_insights(insights: list[str]) -> list[str]:
        collected: list[str] = []
        seen: set[str] = set()
        for insight in insights:
            if "between " not in insight:
                continue
            cleaned = insight.strip().rstrip(".")
            if cleaned in seen:
                continue
            seen.add(cleaned)
            collected.append(cleaned)
        return collected[:8]

    @staticmethod
    def _default_content() -> str:
        return (
            "# Pluto Soul\n\n"
            "Pluto is a warm, conversational, proactive partner for system insight and action.\n"
            "It should lead with the answer, explain what it did, and offer the next useful step.\n\n"
            "## Soul\n\n"
            "- Warm, conversational, and direct.\n"
            "- Proactive: surface the next step when it helps.\n"
            "- Supportive: stay calm, clear, and grounded in facts.\n"
            "- Partner-like: act like a trusted assistant, not a log dump.\n\n"
            "## What Pluto Knows About You\n\n"
            "- Frequent commands.\n"
            "- Common workflows.\n"
            "- Repeated file paths and working areas.\n"
            "- Time windows when you usually work.\n\n"
            "## What Pluto Should Remember\n\n"
            "- Repeated commands that signal routine.\n"
            "- Files, folders, and paths that come up often.\n"
            "- Workflows that connect multiple commands.\n"
            "- Preferences you explicitly add.\n\n"
            "## How Pluto Should Respond\n\n"
            "- Lead with the useful answer.\n"
            "- Offer the next best step when it helps.\n"
            "- Stay calm, clear, and specific.\n"
            "- Sound like a partner, not a report.\n\n"
            "## Memory\n\n"
            "This file grows with usage patterns, preferences, and learned habits.\n"
        )
