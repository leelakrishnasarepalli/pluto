from __future__ import annotations

import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


_IGNORED_COMMANDS = {
    "history",
    "replay",
    "version",
    "prefs.show",
    "prefs.add",
    "prefs.analyze",
}


@dataclass(slots=True)
class PreferenceAnalysis:
    insights: list[str]
    command_counts: dict[str, int]
    path_counts: dict[str, int]
    workflow_counts: dict[str, int]


@dataclass(slots=True)
class PreferenceContentAnalysis:
    insights: list[str]
    sections: dict[str, list[str]]


def analyze_entries(entries: list[dict[str, Any]]) -> PreferenceAnalysis:
    usable_entries = [
        entry
        for entry in entries
        if isinstance(entry.get("command"), str) and entry["command"] not in _IGNORED_COMMANDS
    ]

    command_counter = Counter(entry["command"] for entry in usable_entries)
    path_counter: Counter[str] = Counter()
    workflow_counter: Counter[str] = Counter()
    command_hours: dict[str, Counter[int]] = defaultdict(Counter)

    ordered_entries = sorted(
        usable_entries,
        key=lambda entry: _parse_timestamp(entry.get("timestamp")),
    )
    ordered_commands = [str(entry["command"]) for entry in ordered_entries]
    for left, right in zip(ordered_commands, ordered_commands[1:]):
        if left == right:
            continue
        workflow_counter[f"{left} -> {right}"] += 1

    for entry in ordered_entries:
        command = str(entry["command"])
        hour = _parse_timestamp(entry.get("timestamp")).astimezone().hour
        command_hours[command][hour] += 1
        for value in _collect_path_like_values(entry):
            path_counter[value] += 1

    insights: list[str] = []

    for command, count in command_counter.most_common(5):
        if count < 2:
            continue
        insights.append(f"User frequently runs {command} ({count} times).")

    for command, hours in command_hours.items():
        insight = _time_window_insight(command, hours)
        if insight is not None:
            insights.append(insight)

    for path, count in path_counter.most_common(5):
        if count < 2:
            continue
        insights.append(f"Frequent file path: {path} ({count} uses).")

    for workflow, count in workflow_counter.most_common(5):
        if count < 2:
            continue
        insights.append(f"Common workflow: {workflow} ({count} times).")

    if not insights:
        insights.append("No strong usage patterns found yet. Pluto is still learning the shape of the work.")

    return PreferenceAnalysis(
        insights=insights,
        command_counts=dict(command_counter),
        path_counts=dict(path_counter),
        workflow_counts=dict(workflow_counter),
    )


def analyze_preferences_content(content: str) -> PreferenceContentAnalysis:
    sections = _parse_markdown_sections(content)
    insights: list[str] = []

    notes = sections.get("Notes", [])
    for note in notes[:8]:
        if not note:
            continue
        synthesized = _summarize_preference_note(note)
        if synthesized is not None:
            insights.append(synthesized)
        else:
            insights.append(f"Note: {note.rstrip('.')}.")

    soul_bullets = sections.get("Soul", [])
    if soul_bullets:
        style_bits = _pick_preference_bits(soul_bullets, ("warm", "conversational", "direct", "proactive", "supportive", "partner-like"))
        if style_bits:
            insights.append("Style preferences: " + ", ".join(style_bits) + ".")

    response_bullets = sections.get("How Pluto Should Respond", [])
    if response_bullets:
        response_bits = _pick_preference_bits(response_bullets, ("lead", "answer", "step", "calm", "clear", "specific", "useful"))
        if response_bits:
            insights.append("Response guidance: " + ", ".join(response_bits) + ".")

    memory_sections = sections.get("What Pluto Knows About You", []) + sections.get("What Pluto Should Remember", [])
    memory_bits = _pick_preference_bits(memory_sections, ("frequent", "workflows", "paths", "preferences", "routine", "time windows"))
    if memory_bits:
        insights.append("Known preferences: " + ", ".join(memory_bits) + ".")

    if not insights:
        insights.append("No explicit preference notes found yet.")

    return PreferenceContentAnalysis(insights=insights, sections=sections)


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return datetime.fromtimestamp(0)


def _collect_path_like_values(value: Any) -> set[str]:
    collected: set[str] = set()
    _collect_path_like_values_inner(value, collected, path_key=False)
    return collected


def _collect_path_like_values_inner(value: Any, collected: set[str], path_key: bool) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            next_path_key = path_key or _looks_like_path_key(str(key))
            _collect_path_like_values_inner(item, collected, next_path_key)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _collect_path_like_values_inner(item, collected, path_key)
        return
    if isinstance(value, Path):
        candidate = str(value.expanduser())
        if value.expanduser().exists():
            collected.add(candidate)
        return
    if isinstance(value, str) and (path_key or _looks_like_path_string(value)):
        candidate = _normalize_path_string(value)
        resolved = Path(candidate).expanduser()
        if resolved.exists() or candidate in {".", ".."}:
            collected.add(candidate)


def _looks_like_path_key(key: str) -> bool:
    lowered = key.lower()
    return lowered in {"path", "root", "store", "file", "filepath", "directory", "dir"} or lowered.endswith(
        ("path", "root", "file", "dir")
    )


def _looks_like_path_string(value: str) -> bool:
    if not value:
        return False
    if "\n" in value or "\r" in value:
        return False
    stripped = value.strip()
    if stripped.startswith(("~", "/", "./", "../")):
        return True
    if os.sep in stripped:
        if " " in stripped:
            return False
        prefix, _, _ = stripped.partition(os.sep)
        if ":" in prefix:
            return False
        return True
    suffixes = (".md", ".json", ".jsonl", ".txt", ".py", ".toml", ".yaml", ".yml", ".csv")
    return stripped.endswith(suffixes)


def _normalize_path_string(value: str) -> str:
    if value.startswith(("~", "/", "./", "../")):
        return str(Path(value).expanduser())
    return value


def _time_window_insight(command: str, hours: Counter[int]) -> str | None:
    if not hours:
        return None
    best_hour, best_count = hours.most_common(1)[0]
    if best_count < 2:
        return None
    lower = max(0, best_hour - 1)
    upper = min(23, best_hour + 1)
    if command == "cpu":
        action = "checks CPU"
    elif command == "memory":
        action = "checks memory"
    elif command == "disk":
        action = "checks disk usage"
    elif command == "files.search":
        action = "searches files"
    elif command == "files.open":
        action = "opens files"
    else:
        action = f"runs {command}"
    return f"User frequently {action} between {lower_to_label(lower)} and {lower_to_label(upper)}."


def lower_to_label(hour: int) -> str:
    if hour == 0:
        return "12am"
    if 1 <= hour < 12:
        return f"{hour}am"
    if hour == 12:
        return "12pm"
    return f"{hour - 12}pm"


def _parse_markdown_sections(content: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = "Preamble"
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            current = line.lstrip("#").strip() or current
            sections.setdefault(current, [])
            continue
        if line.startswith(("-", "*")):
            sections.setdefault(current, [])
            sections[current].append(line.lstrip("-* ").strip())
            continue
        sections.setdefault(current, [])
        sections[current].append(line)
    return sections


def _pick_preference_bits(lines: list[str], keywords: tuple[str, ...]) -> list[str]:
    picked: list[str] = []
    seen: set[str] = set()
    lowered_keywords = tuple(keyword.lower() for keyword in keywords)
    for line in lines:
        lowered = line.lower()
        if not any(keyword in lowered for keyword in lowered_keywords):
            continue
        cleaned = line.strip().rstrip(".")
        if cleaned in seen:
            continue
        seen.add(cleaned)
        picked.append(cleaned)
    return picked[:8]


def _summarize_preference_note(note: str) -> str | None:
    cleaned = " ".join(note.split()).strip().rstrip(".")
    if not cleaned:
        return None

    match = re.match(r"(?i)^i\s+play\s+(.+)$", cleaned)
    if match:
        activity = match.group(1).strip()
        if activity:
            return f"You like to play {activity}."

    match = re.match(r"(?i)^i\s+like\s+to\s+play\s+(.+)$", cleaned)
    if match:
        activity = match.group(1).strip()
        if activity:
            return f"You like to play {activity}."

    match = re.match(r"(?i)^i\s+like\s+(.+)$", cleaned)
    if match:
        preference = match.group(1).strip()
        if preference:
            return f"You like {preference}."

    match = re.match(r"(?i)^i\s+enjoy\s+(.+)$", cleaned)
    if match:
        preference = match.group(1).strip()
        if preference:
            return f"You enjoy {preference}."

    match = re.match(r"(?i)^i\s+prefer\s+(.+)$", cleaned)
    if match:
        preference = match.group(1).strip()
        if preference:
            return f"You prefer {preference}."

    return None
