from __future__ import annotations

import json
import logging
import re
from textwrap import shorten
from collections.abc import Callable
from functools import wraps
from typing import Any, ParamSpec, TypeVar

import typer

from pluto import __version__
from pluto.core.errors import PlutoError
from pluto.core.memory_summary import disk_usage_summary, format_gib, memory_usage_summary
from pluto.core.models import JSONResponse, Status, error, ok

logger = logging.getLogger(__name__)

P = ParamSpec("P")
R = TypeVar("R")


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def emit(response: JSONResponse) -> None:
    for line in _render_assistant_lines(response):
        typer.echo(line)


def _render_assistant_lines(response: JSONResponse) -> list[str]:
    if response.status == Status.ERROR:
        lines: list[str] = []
        message = response.message.strip() if isinstance(response.message, str) else ""
        lines.append(message or "Pluto ran into issues, try again.")
        if isinstance(response.data, dict):
            command = response.data.get("command")
            if isinstance(command, str) and command.strip():
                lines.append(f"Command: {command.strip()}")
        return lines

    lines: list[str] = []
    summary = _limit_sentences(_pick_summary_text(response.message, response.data), limit=2)
    details = _render_data(response.data, message=response.message)
    if details and summary and details[0].strip().startswith(summary.strip()):
        summary = ""
    if summary:
        lines.append(summary)
    if details and summary and details[0].strip() == summary.strip():
        details = details[1:]
    detail_limit = 3
    if isinstance(response.data, dict) and isinstance(response.data.get("files"), list):
        detail_limit = 40
    elif isinstance(response.data, dict) and isinstance(response.data.get("matches"), list):
        detail_limit = 12
    elif isinstance(response.data, dict) and isinstance(response.data.get("content_insights"), list):
        detail_limit = 12
    elif isinstance(response.data, dict) and isinstance(response.data.get("processes"), list):
        detail_limit = 12
    elif isinstance(response.data, dict) and isinstance(response.data.get("entries"), list):
        detail_limit = 40
    elif isinstance(response.data, dict) and response.data.get("mode") == "summary" and isinstance(response.data.get("notes"), list):
        detail_limit = 60
    elif isinstance(response.data, dict) and ("content" in response.data or "excerpt" in response.data) and "path" in response.data:
        detail_limit = 400
    elif isinstance(response.data, dict) and isinstance(response.data.get("workflows"), list):
        detail_limit = 80
    elif isinstance(response.data, dict) and isinstance(response.data.get("directories"), list):
        detail_limit = 40
    elif isinstance(response.data, dict) and isinstance(response.data.get("workflow"), dict) and isinstance(response.data.get("steps"), list):
        detail_limit = 80
    elif isinstance(response.data, dict) and isinstance(response.data.get("items"), list):
        detail_limit = 20
    elif isinstance(response.data, dict) and isinstance(response.data.get("executed_steps"), list):
        detail_limit = 40
    elif isinstance(response.data, dict) and isinstance(response.data.get("usb"), dict) and isinstance(response.data.get("bluetooth"), dict) and "total" in response.data:
        detail_limit = 20
    elif isinstance(response.data, dict) and isinstance(response.data.get("nearby_networks"), list):
        detail_limit = 60
    elif isinstance(response.data, dict) and isinstance(response.data.get("networks"), list):
        detail_limit = 60
    elif isinstance(response.data, dict) and "current_network" in response.data and "connection_state" in response.data and "interface" in response.data:
        detail_limit = 12
    elif isinstance(response.data, dict) and response.data.get("period") == "week" and isinstance(response.data.get("days"), list):
        detail_limit = 20
    elif isinstance(response.data, dict) and response.data.get("period") == "yesterday" and isinstance(response.data.get("app_usage"), list):
        detail_limit = 12
    elif isinstance(response.data, dict) and response.data.get("period") == "insights":
        detail_limit = 16
    if details:
        lines.extend(details[:detail_limit])
    return [line for line in lines if line and str(line).strip()]


def _pick_summary_text(message: str, data: Any) -> str:
    if isinstance(message, str) and message.strip() and message.strip().lower() != "ok":
        return message.strip()
    if isinstance(data, dict):
        for key in ("answer", "summary", "message", "recommendation"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return _summarize_mapping(data)
    if isinstance(data, list):
        return f"Returned {len(data)} item{'s' if len(data) != 1 else ''}."
    if data is not None:
        return str(data)
    return "Done."


def _render_data(data: Any, *, message: str | None = None) -> list[str]:
    if data is None:
        return []
    if isinstance(data, dict):
        return _render_mapping(data, message=message)
    if isinstance(data, list):
        return _render_sequence(data)
    return [shorten(str(data), width=160, placeholder="…")]


def _render_mapping(mapping: dict[str, Any], *, indent: int = 0, message: str | None = None) -> list[str]:
    lines: list[str] = []
    pad = "  " * indent

    if _looks_like_ask_payload(mapping):
        return _render_ask_result(mapping)
    if mapping.get("mode") == "summary" and isinstance(mapping.get("notes"), list):
        return _render_preferences_summary(mapping)
    if "files" in mapping and isinstance(mapping.get("files"), list):
        return _render_largest_files(mapping)
    if "processes" in mapping and isinstance(mapping.get("processes"), list):
        return _render_processes(mapping)
    if "matches" in mapping and isinstance(mapping.get("matches"), list):
        return _render_search_results(mapping)
    if "entries" in mapping and isinstance(mapping.get("entries"), list):
        return _render_history(mapping)
    if "items" in mapping and isinstance(mapping.get("items"), list) and _looks_like_url_alias_items(mapping.get("items", [])):
        return _render_url_aliases(mapping)
    if "content_insights" in mapping and isinstance(mapping.get("content_insights"), list):
        return _render_preferences_analysis(mapping)
    if ("content" in mapping or "excerpt" in mapping) and "path" in mapping:
        return _render_preferences(mapping)
    if "workflows" in mapping and isinstance(mapping.get("workflows"), list):
        return _render_workflows(mapping)
    if "workflow" in mapping and isinstance(mapping.get("workflow"), dict) and isinstance(mapping.get("steps"), list):
        return _render_workflow_run(mapping)
    if "executed_steps" in mapping and isinstance(mapping.get("executed_steps"), list):
        return _render_executed_steps(mapping)
    if isinstance(mapping.get("usb"), dict) and isinstance(mapping.get("bluetooth"), dict) and "total" in mapping:
        return _render_connected_devices(mapping)
    if "nearby_networks" in mapping and isinstance(mapping.get("nearby_networks"), list):
        return _render_wifi_networks(mapping)
    if "current_network" in mapping and "connection_state" in mapping and "interface" in mapping:
        return _render_wifi_status(mapping)
    if "active_time" in mapping and "idle_time" in mapping and mapping.get("period") in {"yesterday", "week"}:
        return _render_activity_stats(mapping)
    if "most_productive" in mapping and "biggest_distraction" in mapping:
        return _render_activity_insights(mapping)
    if "directories" in mapping and isinstance(mapping.get("directories"), list) and "filesystem" in mapping:
        return _render_storage_breakdown(mapping)
    if "virtual" in mapping:
        memory_line = memory_usage_summary(mapping)
        if memory_line:
            lines.append(f"{pad}{memory_line}" if indent else memory_line)
            virtual = mapping.get("virtual")
            if isinstance(virtual, dict):
                for key in ("used", "available", "free", "total"):
                    value = virtual.get(key)
                    if value is not None:
                        formatted = format_gib(value)
                        if formatted is not None:
                            lines.append(f"{pad}{key}: {formatted}")
                percent = virtual.get("percent")
                if isinstance(percent, (int, float)):
                    lines.append(f"{pad}percent: {percent:.1f}%")
            swap = mapping.get("swap")
            if isinstance(swap, dict):
                lines.append(f"{pad}swap:")
                for key in ("used", "free", "total"):
                    value = swap.get(key)
                    if value is not None:
                        formatted = format_gib(value)
                        if formatted is not None:
                            lines.append(f"{pad}  {key}: {formatted}")
                percent = swap.get("percent")
                if isinstance(percent, (int, float)):
                    lines.append(f"{pad}  percent: {percent:.1f}%")
            return lines
    if {"used", "total", "free", "percent"}.issubset(mapping.keys()) and "virtual" not in mapping:
        disk_line = disk_usage_summary(mapping)
        if disk_line:
            lines.append(f"{pad}{disk_line}" if indent else disk_line)
            path = mapping.get("path")
            if path is not None:
                lines.append(f"{pad}path: {path}")
            for key in ("used", "free", "total"):
                value = mapping.get(key)
                if value is not None:
                    formatted = format_gib(value)
                    if formatted is not None:
                        lines.append(f"{pad}{key}: {formatted}")
            percent = mapping.get("percent")
            if isinstance(percent, (int, float)):
                lines.append(f"{pad}percent: {percent:.1f}%")
            return lines
    if indent == 0:
        compact = _compact_mapping_summary(mapping)
        if compact:
            return [f"{pad}{compact}"]

    special_keys = ("answer", "summary", "recommendation", "message")
    for key in special_keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip() and value.strip() != (message or "").strip():
            lines.append(f"{pad}{_limit_sentences(value.strip(), limit=2)}")
            break

    for key, value in mapping.items():
        if key in special_keys:
            continue
        lines.extend(_render_entry(key, value, indent=indent))
    return lines


def _render_processes(mapping: dict[str, Any]) -> list[str]:
    count = mapping.get("count")
    limit = mapping.get("limit")
    source = mapping.get("source")
    processes = mapping.get("processes", [])
    lines: list[str] = []
    if isinstance(count, int) and isinstance(limit, int):
        lines.append(f"Here are the top {count} running processes out of your requested limit of {limit}.")
    elif isinstance(count, int):
        lines.append(f"Here are the top {count} running processes.")
    if isinstance(source, str) and source.strip():
        lines.append(f"Source: {source.strip()}.")
    if isinstance(processes, list) and processes:
        show_limit = limit if isinstance(limit, int) and limit > 0 else len(processes)
        for item in processes[:show_limit]:
            if not isinstance(item, dict):
                continue
            pid = item.get("pid")
            name = item.get("name") or item.get("command_line") or "process"
            cpu = item.get("cpu_percent")
            mem = item.get("memory_percent")
            bits = [str(name)]
            if isinstance(pid, int):
                bits.append(f"pid {pid}")
            if isinstance(cpu, (int, float)):
                bits.append(f"cpu {float(cpu):.1f}%")
            if isinstance(mem, (int, float)):
                bits.append(f"mem {float(mem):.1f}%")
            lines.append("- " + " | ".join(bits))
    return lines


def _render_search_results(mapping: dict[str, Any]) -> list[str]:
    query = mapping.get("query")
    root = mapping.get("root")
    searched_roots = mapping.get("searched_roots", [])
    matches = mapping.get("matches", [])
    total = mapping.get("total_matches")
    limit = mapping.get("limit")
    kind = mapping.get("kind")
    lines: list[str] = []

    if isinstance(total, int) and isinstance(limit, int):
        shown = len(matches) if isinstance(matches, list) else 0
        kind_text = f" ({kind})" if isinstance(kind, str) and kind.strip() and kind != "both" else ""
        root_text = None
        if isinstance(searched_roots, list) and searched_roots:
            root_text = ", ".join(str(item) for item in searched_roots if item is not None)
        elif root is not None:
            root_text = str(root)
        if root_text:
            lines.append(f"Found {total} matches for '{query}' under {root_text}{kind_text}. Showing top {shown} locations.")
        else:
            lines.append(f"Found {total} matches for '{query}'{kind_text}. Showing top {shown} locations.")
    elif root is not None:
        lines.append(f"Search completed under {root}.")

    if isinstance(matches, list) and matches:
        lines.append("Top locations:")
        for item in matches[:10]:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            kind = item.get("kind")
            if path is None:
                continue
            if isinstance(kind, str) and kind.strip():
                lines.append(f"- {path} ({kind})")
            else:
                lines.append(f"- {path}")
    return lines


def _render_workflows(mapping: dict[str, Any]) -> list[str]:
    workflows = mapping.get("workflows", [])
    count = mapping.get("count")
    path = mapping.get("path")
    lines: list[str] = []

    if isinstance(count, int):
        if count == 0:
            lines.append("I found no workflows yet.")
            return lines
        lines.append(f"I found {count} workflows:")

    if isinstance(workflows, list):
        for item in workflows:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            step_count = item.get("step_count")
            description = item.get("description")
            if isinstance(name, str) and name.strip():
                label = name.strip()
                if isinstance(step_count, int):
                    lines.append(f"- {label} ({step_count} steps)")
                else:
                    lines.append(f"- {label}")
                if isinstance(description, str) and description.strip():
                    lines.append(f"  {description.strip()}")

    if path is not None:
        lines.append(f"Workflows path: {path}")

    return lines


def _render_workflow_run(mapping: dict[str, Any]) -> list[str]:
    workflow = mapping.get("workflow", {})
    steps = mapping.get("steps", [])
    lines: list[str] = []

    if isinstance(workflow, dict):
        name = workflow.get("name")
        description = workflow.get("description")
        if isinstance(name, str) and name.strip():
            lines.append(f"Workflow: {name.strip()}")
        if isinstance(description, str) and description.strip():
            lines.append(f"Description: {description.strip()}")

    if not isinstance(steps, list) or not steps:
        lines.append("No workflow steps were executed.")
        return lines

    lines.append("Step results:")
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            continue
        command = step.get("command")
        status = step.get("status")
        result = step.get("result")
        if not isinstance(command, str) or not command.strip():
            continue

        status_text = str(status).strip() if isinstance(status, str) and status.strip() else "unknown"
        summary = ""
        if isinstance(result, dict):
            message = result.get("message")
            data = result.get("data")
            if isinstance(data, dict):
                summary = _workflow_step_summary(command.strip(), data).strip()
            if not summary:
                summary = _pick_summary_text(message if isinstance(message, str) else "", data).strip()
        if summary:
            lines.append(f"{index}. {command.strip()} [{status_text}] - {summary}")
        else:
            lines.append(f"{index}. {command.strip()} [{status_text}]")

    return lines


def _workflow_step_summary(command: str, data: dict[str, Any]) -> str:
    if command == "stats.yesterday":
        parts: list[str] = []
        active_time = data.get("active_time")
        idle_time = data.get("idle_time")
        if isinstance(active_time, str) and active_time.strip() and isinstance(idle_time, str) and idle_time.strip():
            parts.append(f"Active {active_time.strip()}, idle {idle_time.strip()}")
        top_app = _top_app_usage(data.get("app_usage"))
        if top_app:
            parts.append(f"Top app {top_app}")
        peak = _top_peak_hour(data.get("peak_hours"))
        if peak:
            parts.append(f"Peak {peak}")
        return ". ".join(parts) + "." if parts else ""

    if command == "stats.week":
        parts = []
        total_time = data.get("total_active_time")
        avg_time = data.get("avg_active_time")
        if isinstance(total_time, str) and total_time.strip() and isinstance(avg_time, str) and avg_time.strip():
            parts.append(f"Total {total_time.strip()}, avg {avg_time.strip()}/day")
        top_app = _top_app_usage(data.get("app_usage"))
        if top_app:
            parts.append(f"Top app {top_app}")
        focus = data.get("focus_time_per_day")
        distraction = data.get("distraction_time_per_day")
        if isinstance(focus, str) and focus.strip() and isinstance(distraction, str) and distraction.strip():
            parts.append(f"Focus {focus.strip()}/day vs distraction {distraction.strip()}/day")
        return ". ".join(parts) + "." if parts else ""

    if command == "insights":
        parts = []
        most_productive = data.get("most_productive")
        if isinstance(most_productive, str) and most_productive.strip():
            parts.append(f"Most productive: {most_productive.strip()}")
        biggest_distraction = data.get("biggest_distraction")
        biggest_distraction_time = data.get("biggest_distraction_time")
        if isinstance(biggest_distraction, str) and biggest_distraction.strip():
            if isinstance(biggest_distraction_time, str) and biggest_distraction_time.strip():
                parts.append(f"Biggest distraction: {biggest_distraction.strip()} ({biggest_distraction_time.strip()})")
            else:
                parts.append(f"Biggest distraction: {biggest_distraction.strip()}")
        deep_work_avg = data.get("deep_work_avg")
        if isinstance(deep_work_avg, str) and deep_work_avg.strip():
            parts.append(f"Deep work avg: {deep_work_avg.strip()}")
        return ". ".join(parts) + "." if parts else ""

    return ""


def _top_app_usage(app_usage: Any) -> str:
    if not isinstance(app_usage, list) or not app_usage:
        return ""
    first = app_usage[0]
    if not isinstance(first, dict):
        return ""
    name = first.get("name")
    duration = first.get("duration")
    if isinstance(name, str) and name.strip() and isinstance(duration, str) and duration.strip():
        return f"{name.strip()}: {duration.strip()}"
    return ""


def _top_peak_hour(peak_hours: Any) -> str:
    if not isinstance(peak_hours, list) or not peak_hours:
        return ""
    first = peak_hours[0]
    if not isinstance(first, dict):
        return ""
    rng = first.get("range")
    duration = first.get("duration")
    if isinstance(rng, str) and rng.strip() and isinstance(duration, str) and duration.strip():
        return f"{rng.strip()} ({duration.strip()})"
    if isinstance(rng, str) and rng.strip():
        return rng.strip()
    return ""


def _render_history(mapping: dict[str, Any]) -> list[str]:
    count = mapping.get("count")
    entries = mapping.get("entries", [])
    lines: list[str] = []
    if isinstance(count, int):
        if count == 0:
            lines.append("No recent commands found.")
            return lines
        lines.append(f"Recent commands ({count}):")
    elif isinstance(entries, list) and entries:
        lines.append("Recent commands:")

    if isinstance(entries, list):
        for item in entries:
            if not isinstance(item, dict):
                continue
            timestamp = item.get("timestamp")
            command = item.get("command")
            entry_id = item.get("id")
            args = item.get("args")

            parts: list[str] = []
            if isinstance(timestamp, str) and timestamp.strip():
                parts.append(timestamp.strip())
            if isinstance(command, str) and command.strip():
                parts.append(command.strip())

            if isinstance(args, dict) and args:
                serialized_args = json.dumps(args, ensure_ascii=False, sort_keys=True)
                parts.append(serialized_args)

            row = " | ".join(parts) if parts else "unknown command"
            if isinstance(entry_id, str) and entry_id.strip():
                lines.append(f"- {row} [id: {entry_id.strip()}]")
            else:
                lines.append(f"- {row}")
    return lines


def _render_url_aliases(mapping: dict[str, Any]) -> list[str]:
    path = mapping.get("path")
    count = mapping.get("count")
    items = mapping.get("items", [])
    issues = mapping.get("issues", [])
    lines: list[str] = []

    if isinstance(count, int):
        lines.append(f"URL aliases ({count}):")
    else:
        lines.append("URL aliases:")
    if path is not None:
        lines.append(f"Path: {path}")

    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            alias = item.get("alias")
            url = item.get("url")
            if isinstance(alias, str) and isinstance(url, str):
                lines.append(f"- {alias}: {url}")

    if isinstance(issues, list) and issues:
        lines.append("Issues:")
        for issue in issues[:5]:
            if isinstance(issue, str) and issue.strip():
                lines.append(f"- {issue.strip()}")
    return lines


def _render_executed_steps(mapping: dict[str, Any]) -> list[str]:
    answer = mapping.get("answer")
    steps = mapping.get("executed_steps", [])
    lines: list[str] = []
    if isinstance(answer, str) and answer.strip():
        lines.append(_limit_sentences(answer.strip(), limit=2))
    if isinstance(steps, list) and steps:
        lines.append("Executed steps:")
        for step in steps[:5]:
            if not isinstance(step, dict):
                continue
            command = step.get("command", "step")
            status = step.get("status", "unknown")
            lines.append(f"- {command}: {status}")
            result = step.get("result")
            if isinstance(result, dict):
                payload = step.get("data") if isinstance(step.get("data"), dict) else result.get("data")
                if not isinstance(payload, dict):
                    payload = result.get("data") if isinstance(result.get("data"), dict) else result
                if isinstance(payload, dict) and "matches" in payload and isinstance(payload.get("matches"), list):
                    nested = _render_search_results(payload)
                else:
                    nested = _render_mapping(payload, indent=1) if isinstance(payload, dict) else []
                nested_limit = 12
                if isinstance(payload, dict) and isinstance(payload.get("entries"), list):
                    nested_limit = 30
                elif isinstance(payload, dict) and isinstance(payload.get("files"), list):
                    requested_limit = payload.get("limit")
                    if isinstance(requested_limit, int) and requested_limit > 0:
                        nested_limit = min(40, requested_limit + 4)
                    else:
                        nested_limit = 20
                elif isinstance(payload, dict) and isinstance(payload.get("usb"), dict) and isinstance(payload.get("bluetooth"), dict):
                    nested_limit = 20
                trimmed = nested[:nested_limit]
                while trimmed and trimmed[-1].strip().endswith(":"):
                    trimmed = trimmed[:-1]
                lines.extend(trimmed)
    return lines


def _looks_like_ask_payload(mapping: dict[str, Any]) -> bool:
    return (
        isinstance(mapping.get("query"), str)
        and isinstance(mapping.get("plan"), dict)
        and isinstance(mapping.get("executed_steps"), list)
    )


def _render_ask_result(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    answer = mapping.get("answer")
    has_answer = False
    if isinstance(answer, str) and answer.strip():
        lines.append(_limit_sentences(answer.strip(), limit=2))
        has_answer = True

    dry_run = mapping.get("dry_run")
    steps = mapping.get("executed_steps")
    if dry_run is True and isinstance(mapping.get("plan"), dict):
        actions = mapping["plan"].get("actions")
        if isinstance(actions, list) and actions:
            commands = [
                item.get("command")
                for item in actions
                if isinstance(item, dict) and isinstance(item.get("command"), str)
            ]
            if commands:
                lines.append("Planned steps: " + ", ".join(commands[:4]) + ".")
        return lines

    if has_answer:
        if isinstance(steps, list) and steps:
            lines.extend(_render_ask_step_summaries(steps))
        return lines

    if isinstance(steps, list):
        first_error = next((step for step in steps if isinstance(step, dict) and step.get("status") == "error"), None)
        if isinstance(first_error, dict):
            command = first_error.get("command")
            result = first_error.get("result")
            error_message = None
            if isinstance(result, dict):
                raw = result.get("message")
                if isinstance(raw, str) and raw.strip():
                    error_message = _limit_sentences(raw.strip(), limit=1)
            if isinstance(command, str) and error_message:
                lines.append(f"I hit an issue running {command}: {error_message}")
            elif error_message:
                lines.append(error_message)
            elif isinstance(command, str):
                lines.append(f"I hit an issue running {command}.")

    return lines


def _render_ask_step_summaries(steps: list[Any]) -> list[str]:
    lines: list[str] = ["Step summaries:"]
    shown = 0
    for step in steps:
        if shown >= 8:
            break
        if not isinstance(step, dict):
            continue
        command = step.get("command")
        status = step.get("status")
        result = step.get("result")
        if not isinstance(command, str) or not command.strip():
            continue

        status_text = status.strip() if isinstance(status, str) and status.strip() else "unknown"
        summary_text = ""
        payload: dict[str, Any] | None = None
        if isinstance(result, dict):
            message = result.get("message")
            data = result.get("data")
            payload = data if isinstance(data, dict) else None
            if isinstance(message, str):
                summary_text = _pick_summary_text(message, data)
            else:
                summary_text = _pick_summary_text("", data)

        if command.strip() == "storage.breakdown" and isinstance(payload, dict):
            summary_text = _storage_breakdown_step_summary(payload)

        if command.strip() == "prefs.show" and isinstance(payload, dict) and payload.get("mode") == "summary":
            notes = payload.get("notes", [])
            if isinstance(notes, list):
                note_values = [item.strip() for item in notes if isinstance(item, str) and item.strip()]
                if note_values:
                    preview = ", ".join(note_values[:3])
                    summary_text = f"Saved notes: {preview}."
                else:
                    summary_text = "Saved notes: none yet."

        compact = _limit_sentences(summary_text.strip(), limit=1) if isinstance(summary_text, str) and summary_text.strip() else ""
        if compact:
            lines.append(f"- {command.strip()} [{status_text}]: {compact}")
        else:
            lines.append(f"- {command.strip()} [{status_text}]")
        shown += 1
    return lines


def _render_activity_stats(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    period = mapping.get("period")

    active_time = mapping.get("active_time")
    idle_time = mapping.get("idle_time")
    if isinstance(active_time, str) and active_time.strip():
        lines.append(f"Active time: {active_time.strip()}")
    if isinstance(idle_time, str) and idle_time.strip():
        lines.append(f"Idle time: {idle_time.strip()}")

    if period == "week":
        days = mapping.get("days", [])
        if isinstance(days, list) and days:
            for item in days[:7]:
                if not isinstance(item, dict):
                    continue
                day = item.get("day")
                value = item.get("active_time")
                if isinstance(day, str) and isinstance(value, str):
                    lines.append(f"{day}: {value}")
            total_time = mapping.get("total_active_time")
            avg_time = mapping.get("avg_active_time")
            if isinstance(total_time, str) and total_time.strip():
                lines.append(f"Total: {total_time.strip()}")
            if isinstance(avg_time, str) and avg_time.strip():
                lines.append(f"Avg: {avg_time.strip()}/day")

    app_usage = mapping.get("app_usage", [])
    if isinstance(app_usage, list) and app_usage:
        lines.append("App usage:")
        for item in app_usage[:5]:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            duration = item.get("duration")
            if isinstance(name, str) and isinstance(duration, str):
                lines.append(f"- {name}: {duration}")

    focus_time = mapping.get("focus_time_per_day") if period == "week" else mapping.get("focus_time")
    distraction_time = mapping.get("distraction_time_per_day") if period == "week" else mapping.get("distraction_time")
    if isinstance(focus_time, str) and focus_time.strip():
        lines.append(f"Focus time: {focus_time.strip()}")
    if isinstance(distraction_time, str) and distraction_time.strip():
        lines.append(f"Distraction time: {distraction_time.strip()}")

    peak_hours = mapping.get("peak_hours", [])
    if isinstance(peak_hours, list) and peak_hours:
        top = peak_hours[0]
        if isinstance(top, dict):
            rng = top.get("range")
            if isinstance(rng, str) and rng.strip():
                lines.append(f"Peak productivity: {rng.strip()}")
    return lines


def _render_activity_insights(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    most_productive = mapping.get("most_productive")
    biggest_distraction = mapping.get("biggest_distraction")
    biggest_distraction_time = mapping.get("biggest_distraction_time")
    deep_work_avg = mapping.get("deep_work_avg")
    focus_time = mapping.get("focus_time")
    distraction_time = mapping.get("distraction_time")

    if isinstance(most_productive, str) and most_productive.strip():
        lines.append(f"Most productive: {most_productive.strip()}")
    if isinstance(biggest_distraction, str) and biggest_distraction.strip():
        if isinstance(biggest_distraction_time, str) and biggest_distraction_time.strip():
            lines.append(f"Biggest distraction: {biggest_distraction.strip()} ({biggest_distraction_time.strip()})")
        else:
            lines.append(f"Biggest distraction: {biggest_distraction.strip()}")
    if isinstance(deep_work_avg, str) and deep_work_avg.strip():
        lines.append(f"Deep work avg: {deep_work_avg.strip()}")
    if isinstance(focus_time, str) and focus_time.strip():
        lines.append(f"Focus time: {focus_time.strip()}")
    if isinstance(distraction_time, str) and distraction_time.strip():
        lines.append(f"Distraction time: {distraction_time.strip()}")

    app_usage = mapping.get("app_usage", [])
    if isinstance(app_usage, list) and app_usage:
        lines.append("App usage:")
        for item in app_usage[:5]:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            duration = item.get("duration")
            if isinstance(name, str) and isinstance(duration, str):
                lines.append(f"- {name}: {duration}")
    peak_hours = mapping.get("peak_hours", [])
    if isinstance(peak_hours, list) and peak_hours:
        peak_lines: list[str] = []
        for item in peak_hours[:3]:
            if not isinstance(item, dict):
                continue
            rng = item.get("range")
            duration = item.get("duration")
            if isinstance(rng, str) and isinstance(duration, str):
                peak_lines.append(f"- {rng}: {duration}")
        if peak_lines:
            lines.append("Peak hours:")
            lines.extend(peak_lines)
    return lines


def _render_connected_devices(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    total = mapping.get("total")
    usb = mapping.get("usb", {})
    bluetooth = mapping.get("bluetooth", {})

    if isinstance(total, int):
        lines.append(f"total: {total}")

    usb_count = usb.get("count") if isinstance(usb, dict) else None
    if isinstance(usb_count, int):
        lines.append(f"usb_count: {usb_count}")

    bluetooth_count = bluetooth.get("count") if isinstance(bluetooth, dict) else None
    if isinstance(bluetooth_count, int):
        lines.append(f"bluetooth_count: {bluetooth_count}")

    bluetooth_devices = bluetooth.get("devices") if isinstance(bluetooth, dict) else None
    names: list[str] = []
    if isinstance(bluetooth_devices, list):
        for item in bluetooth_devices:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name.strip())
    if names:
        lines.append("connected_bluetooth_devices:")
        for name in names[:10]:
            lines.append(f"- {name}")

    return lines


def _render_wifi_status(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    interface = mapping.get("interface")
    hardware_port = mapping.get("hardware_port")
    connection_state = mapping.get("connection_state")
    current_network = mapping.get("current_network")
    is_connected = mapping.get("is_connected")
    bssid = mapping.get("bssid")
    rssi = mapping.get("rssi")
    channel = mapping.get("channel")
    security = mapping.get("security")
    ip_address = mapping.get("ip_address")

    if interface is not None:
        lines.append(f"interface: {interface}")
    if hardware_port is not None:
        lines.append(f"hardware_port: {hardware_port}")
    if isinstance(connection_state, str) and connection_state.strip():
        lines.append(f"connection_state: {connection_state.strip()}")
    if isinstance(is_connected, bool):
        lines.append(f"is_connected: {is_connected}")
    if isinstance(current_network, str) and current_network.strip():
        lines.append(f"current_network: {current_network.strip()}")
    else:
        lines.append("current_network: None")
    if isinstance(bssid, str) and bssid.strip():
        lines.append(f"bssid: {bssid.strip()}")
    if rssi is not None:
        lines.append(f"rssi: {rssi}")
    if isinstance(channel, str) and channel.strip():
        lines.append(f"channel: {channel.strip()}")
    if isinstance(security, str) and security.strip():
        lines.append(f"security: {security.strip()}")
    if isinstance(ip_address, str) and ip_address.strip():
        lines.append(f"ip_address: {ip_address.strip()}")
    return lines


def _render_wifi_networks(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    interface = mapping.get("interface")
    hardware_port = mapping.get("hardware_port")
    connected_network = mapping.get("connected_network")
    nearby_networks = mapping.get("nearby_networks", [])
    preferred_networks = mapping.get("preferred_networks", [])
    nearby_count = mapping.get("nearby_count", mapping.get("count"))
    preferred_count = mapping.get("preferred_count")

    if interface is not None:
        lines.append(f"interface: {interface}")
    if hardware_port is not None:
        lines.append(f"hardware_port: {hardware_port}")
    if isinstance(connected_network, str) and connected_network.strip():
        lines.append(f"connected_network: {connected_network.strip()}")
    else:
        lines.append("connected_network: None")

    if isinstance(nearby_count, int):
        lines.append(f"nearby_count: {nearby_count}")
    if isinstance(preferred_count, int):
        lines.append(f"saved_count: {preferred_count}")

    if isinstance(nearby_networks, list):
        lines.append("nearby_networks:")
        for item in nearby_networks[:40]:
            if not isinstance(item, dict):
                continue
            ssid = item.get("ssid")
            if not isinstance(ssid, str) or not ssid.strip():
                continue
            bits = [ssid.strip()]
            if item.get("connected") is True:
                bits.append("connected")
            if item.get("saved") is True:
                bits.append("saved")
            rssi = item.get("rssi")
            if isinstance(rssi, int):
                bits.append(f"rssi {rssi}")
            channel = item.get("channel")
            if isinstance(channel, str) and channel.strip():
                bits.append(f"ch {channel.strip()}")
            lines.append("- " + " | ".join(bits))

    if isinstance(preferred_networks, list):
        lines.append("saved_networks:")
        for item in preferred_networks[:40]:
            if not isinstance(item, dict):
                continue
            ssid = item.get("ssid")
            if isinstance(ssid, str) and ssid.strip():
                lines.append(f"- {ssid.strip()}")

    return lines


def _render_storage_breakdown(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    root = mapping.get("path")
    count = mapping.get("count")
    top_directory = mapping.get("top_directory")
    top_level = mapping.get("top_level_directories", [])
    warning_count = mapping.get("warning_count")

    if root is not None and isinstance(count, int):
        lines.append(f"Analyzed {count} directories under {root}.")
    elif root is not None:
        lines.append(f"Analyzed storage under {root}.")

    if isinstance(top_level, list) and top_level:
        lines.append("Top-level folders:")
        for item in top_level[:6]:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            size = item.get("size_human")
            if isinstance(name, str) and isinstance(size, str):
                lines.append(f"- {name}: {size}")

    if isinstance(top_directory, dict):
        path = top_directory.get("path")
        size = top_directory.get("size_human")
        if path is not None and size is not None:
            lines.append(f"Largest directory at selected depth: {path} ({size})")

    if isinstance(warning_count, int) and warning_count > 0:
        lines.append(f"Skipped {warning_count} restricted paths due to permissions.")
    return lines


def _render_largest_files(mapping: dict[str, Any]) -> list[str]:
    root = mapping.get("path")
    count = mapping.get("count")
    limit = mapping.get("limit")
    files = mapping.get("files", [])
    excluded_count = mapping.get("excluded_count")
    lines: list[str] = []

    if isinstance(count, int) and root is not None:
        if count == 0:
            lines.append(f"No files were found under {root}.")
        else:
            lines.append(f"Found {count} largest files under {root}.")
    elif root is not None:
        lines.append(f"I checked {root}.")

    if isinstance(excluded_count, int) and excluded_count > 0:
        lines.append(f"Skipped {excluded_count} VM or disk-image files.")

    if isinstance(files, list) and files:
        lines.append("Top files:")
        render_limit = len(files)
        if isinstance(limit, int) and limit > 0:
            render_limit = min(limit, len(files))
        for item in files[:render_limit]:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            size = item.get("size_human") or item.get("size_bytes")
            if path is not None and size is not None:
                lines.append(f"- {path} ({size})")
    return lines


def _render_entry(key: str, value: Any, *, indent: int = 0) -> list[str]:
    pad = "  " * indent
    if isinstance(value, dict):
        lines = [f"{pad}{key}:"]
        lines.extend(_render_mapping(value, indent=indent + 1))
        return lines
    if isinstance(value, list):
        lines = [f"{pad}{key}:"]
        lines.extend(_render_sequence(value, indent=indent + 1))
        return lines
    return [f"{pad}{key}: {value}"]


def _render_sequence(items: list[Any], *, indent: int = 0) -> list[str]:
    pad = "  " * indent
    lines: list[str] = []
    for item in items:
        if isinstance(item, dict):
            lines.append(f"{pad}-")
            lines.extend(_render_mapping(item, indent=indent + 1))
        elif isinstance(item, list):
            lines.append(f"{pad}-")
            lines.extend(_render_sequence(item, indent=indent + 1))
        else:
            lines.append(f"{pad}- {_limit_sentences(str(item), limit=1)}")
    return lines


def _compact_mapping_summary(mapping: dict[str, Any]) -> str | None:
    if "files" in mapping and isinstance(mapping.get("files"), list):
        files = mapping.get("files", [])
        count = mapping.get("count")
        root = mapping.get("path")
        top = files[0] if files else None
        if isinstance(top, dict):
            top_path = top.get("path")
            top_size = top.get("size_human") or top.get("size_bytes")
            if isinstance(count, int) and root is not None and top_path is not None and top_size is not None:
                return f"Found {count} largest files under {root}. Largest file: {top_path} ({top_size})."
            if isinstance(count, int) and root is not None:
                return f"Found {count} largest files under {root}."
            if isinstance(count, int):
                return f"Found {count} largest files."

    if "devices" in mapping and isinstance(mapping.get("devices"), list):
        devices = mapping.get("devices", [])
        count = mapping.get("count")
        device_kind = mapping.get("device_kind")
        names = [
            item.get("name")
            for item in devices[:3]
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
        parts = []
        if isinstance(count, int):
            if count == 0 and isinstance(device_kind, str) and device_kind.strip():
                parts.append(f"No {device_kind.strip()} devices were detected.")
            elif count == 0:
                parts.append("No devices were detected.")
            elif isinstance(device_kind, str) and device_kind.strip():
                parts.append(f"Found {count} {device_kind.strip()} devices.")
            else:
                parts.append(f"Found {count} devices.")
        if names:
            parts.append("Devices: " + ", ".join(names) + ".")
        if parts:
            return " ".join(parts)

    if "insights" in mapping and isinstance(mapping.get("insights"), list):
        summary = mapping.get("summary")
        if "content_insights" in mapping and isinstance(mapping.get("content_insights"), list):
            summary = None
        if isinstance(summary, str) and summary.strip():
            return summary.strip()
        insights = mapping.get("insights", [])
        analyzed_entries = mapping.get("analyzed_entries")
        command_counts = mapping.get("command_counts", {})
        count = (
            analyzed_entries
            if isinstance(analyzed_entries, int)
            else sum(command_counts.values()) if isinstance(command_counts, dict) else None
        )
        first_insight = None
        if insights:
            first = insights[0]
            if isinstance(first, str) and first.strip():
                first_insight = first.strip().rstrip(".")
        if isinstance(count, int) and count > 0 and first_insight:
            return f"Analyzed {count} memory entries and found {len(insights)} insights. {first_insight}."
        if isinstance(count, int) and count > 0:
            return f"Analyzed {count} memory entries and found {len(insights)} insights."
        if first_insight:
            return f"Found {len(insights)} insights. {first_insight}."

    if ("content" in mapping or "excerpt" in mapping) and "path" in mapping:
        length = mapping.get("length")
        if isinstance(length, int):
            return f"Preferences file loaded ({length} lines)."
        return "Preferences file loaded."

    if "workflows" in mapping and isinstance(mapping.get("workflows"), list):
        count = mapping.get("count")
        if isinstance(count, int):
            return "I found no workflows yet." if count == 0 else f"I found {count} workflows:"

    if "recommendation" in mapping and isinstance(mapping.get("recommendation"), str):
        recommendation = mapping.get("recommendation")
        if recommendation and isinstance(recommendation, str):
            return recommendation.strip()

    if "networks" in mapping and isinstance(mapping.get("networks"), list):
        networks = mapping.get("networks", [])
        count = mapping.get("count")
        names = [
            item.get("ssid")
            for item in networks[:3]
            if isinstance(item, dict) and isinstance(item.get("ssid"), str)
        ]
        parts = []
        if isinstance(count, int):
            parts.append(
                "No nearby Wi-Fi networks were returned." if count == 0 else f"Found {count} nearby Wi-Fi networks."
            )
        if names:
            parts.append("Nearby networks: " + ", ".join(names) + ".")
        if parts:
            return " ".join(parts)

    if "directories" in mapping and isinstance(mapping.get("directories"), list):
        directories = mapping.get("directories", [])
        count = mapping.get("count")
        root = mapping.get("path")
        top_level = mapping.get("top_level_directories", [])
        skipped_restricted = mapping.get("warning_count")
        top = directories[0] if directories else None
        parts = []
        if isinstance(count, int):
            parts.append(f"Analyzed {count} directories")
        if root is not None:
            parts.append(f"under {root}")
        if isinstance(top_level, list) and top_level:
            top_names: list[str] = []
            for item in top_level[:3]:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                size = item.get("size_human")
                if isinstance(name, str) and name.strip() and isinstance(size, str) and size.strip():
                    top_names.append(f"{name}: {size}")
            if top_names:
                parts.append("Top-level folders: " + ", ".join(top_names))
        if isinstance(top, dict):
            top_path = top.get("path")
            top_size = top.get("size_human")
            if top_path is not None and top_size is not None:
                parts.append(f"Largest directory: {top_path} ({top_size})")
        if isinstance(skipped_restricted, int) and skipped_restricted > 0:
            parts.append(f"Skipped {skipped_restricted} restricted paths")
        if parts:
            return ". ".join(parts) + "."

    if isinstance(mapping.get("action"), str) and isinstance(mapping.get("app"), str):
        action = str(mapping.get("action")).strip()
        app = str(mapping.get("app")).strip()
        if action == "open":
            return f"Opened {app}."
        if action == "close":
            was_running = mapping.get("was_running")
            if was_running is False:
                return f"{app} was not running."
            return f"Closed {app}."

    if isinstance(mapping.get("mode"), str) and ("output_path" in mapping or mapping.get("mode") == "clipboard"):
        mode = str(mapping.get("mode")).strip()
        if mode == "clipboard":
            return "Captured screenshot to clipboard."
        output_path = mapping.get("output_path")
        opened = mapping.get("opened")
        if output_path is not None and opened is True:
            return f"Captured {mode} screenshot to {output_path} and opened it."
        if output_path is not None:
            return f"Captured {mode} screenshot to {output_path}."

    if isinstance(mapping.get("browser"), str) and isinstance(mapping.get("url"), str):
        browser = str(mapping.get("browser")).strip()
        url = str(mapping.get("url")).strip()
        alias = mapping.get("alias")
        if isinstance(alias, str) and alias.strip():
            return f"Opened alias '{alias.strip()}' in {browser}: {url}."
        return f"Opened {url} in {browser}."

    if isinstance(mapping.get("entity"), str):
        entity = str(mapping.get("entity")).strip()
        title = mapping.get("title")
        when = mapping.get("when")
        if entity == "calendar_event" and isinstance(title, str):
            if isinstance(when, str):
                return f"Added calendar event '{title}' for {when}."
            return f"Added calendar event '{title}'."
        if entity in {"reminder", "alarm"} and isinstance(title, str):
            if isinstance(when, str):
                return f"Added {entity.replace('_', ' ')} '{title}' for {when}."
            return f"Added {entity.replace('_', ' ')} '{title}'."
        if entity == "note" and isinstance(title, str):
            return f"Added note '{title}'."

    if "items" in mapping and isinstance(mapping.get("items"), list) and "count" in mapping:
        count = mapping.get("count")
        if isinstance(count, int):
            return f"I found {count} URL aliases."

    if "options" in mapping and isinstance(mapping.get("options"), list):
        options = mapping.get("options", [])
        if isinstance(options, list):
            return f"Available screenshot options: {', '.join(str(item.get('mode')) for item in options if isinstance(item, dict) and isinstance(item.get('mode'), str))}."

    for key in ("answer", "summary", "message", "recommendation"):
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return _limit_sentences(value.strip(), limit=2)

    compact_parts: list[str] = []
    for key in ("count", "status", "path", "command", "current_network", "total"):
        value = mapping.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            compact_parts.append(f"{key}: {value}")
    if compact_parts:
        return "; ".join(compact_parts)
    if len(mapping) == 1:
        key, value = next(iter(mapping.items()))
        if isinstance(value, (str, int, float, bool)):
            return f"{key}: {value}"
    return None


def _looks_like_url_alias_items(items: list[Any]) -> bool:
    if not items:
        return False
    sample = items[0]
    if not isinstance(sample, dict):
        return False
    return isinstance(sample.get("alias"), str) and isinstance(sample.get("url"), str)


def _summarize_mapping(mapping: dict[str, Any]) -> str:
    compact = _compact_mapping_summary(mapping)
    if compact:
        return compact
    keys = ", ".join(list(mapping.keys())[:3])
    return f"Returned details for {keys}." if keys else "Returned details."


def _storage_breakdown_step_summary(mapping: dict[str, Any]) -> str:
    parts: list[str] = []
    count = mapping.get("count")
    root = mapping.get("path")
    top_level = mapping.get("top_level_directories", [])
    top_directory = mapping.get("top_directory")
    warning_count = mapping.get("warning_count")

    if isinstance(count, int):
        if isinstance(root, str) and root.strip():
            parts.append(f"Analyzed {count} directories under {root.strip()}")
        else:
            parts.append(f"Analyzed {count} directories")

    if isinstance(top_level, list) and top_level:
        entries: list[str] = []
        for item in top_level[:3]:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            size = item.get("size_human")
            if isinstance(name, str) and name.strip() and isinstance(size, str) and size.strip():
                entries.append(f"{name.strip()} {size.strip()}")
        if entries:
            parts.append("top-level: " + ", ".join(entries))

    if isinstance(top_directory, dict):
        top_path = top_directory.get("path")
        top_size = top_directory.get("size_human")
        if isinstance(top_path, str) and top_path.strip() and isinstance(top_size, str) and top_size.strip():
            parts.append(f"largest: {top_path.strip()} ({top_size.strip()})")

    if isinstance(warning_count, int) and warning_count > 0:
        parts.append(f"restricted paths skipped: {warning_count}")

    if parts:
        return "; ".join(parts) + "."
    return _summarize_mapping(mapping)


def _render_preferences(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    path = mapping.get("path")
    length = mapping.get("length")
    content = mapping.get("content")
    if not isinstance(content, str):
        content = mapping.get("excerpt") if isinstance(mapping.get("excerpt"), str) else ""

    if path is not None:
        lines.append(f"Preferences file: {path}")
    if isinstance(length, int):
        lines.append(f"Lines: {length}")
    if isinstance(content, str) and content.strip():
        lines.append("Content:")
        for line in content.splitlines():
            if line.strip():
                lines.append(line)
    return lines


def _render_preferences_summary(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    path = mapping.get("path")
    length = mapping.get("length")
    notes = mapping.get("notes", [])
    repeated = mapping.get("repeated_commands", [])
    workflows = mapping.get("common_workflows", [])
    windows = mapping.get("time_windows", [])

    if path is not None:
        lines.append(f"Preferences file: {path}")
    if isinstance(length, int):
        lines.append(f"Lines: {length}")

    if isinstance(notes, list) and notes:
        lines.append("Preference notes:")
        for item in notes[:8]:
            if isinstance(item, str) and item.strip():
                lines.append(f"- {item.strip()}")
    else:
        lines.append("Preference notes: none yet.")

    if isinstance(repeated, list) and repeated:
        lines.append("Repeated commands:")
        for item in repeated[:5]:
            if isinstance(item, str) and item.strip():
                lines.append(f"- {item.strip()}")

    if isinstance(workflows, list) and workflows:
        lines.append("Common workflows:")
        for item in workflows[:5]:
            if isinstance(item, str) and item.strip():
                lines.append(f"- {item.strip()}")

    if isinstance(windows, list) and windows:
        lines.append("Time windows:")
        for item in windows[:5]:
            if isinstance(item, str) and item.strip():
                lines.append(f"- {item.strip()}")
    return lines


def _render_preferences_analysis(mapping: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    summary = mapping.get("summary")
    if isinstance(summary, str) and summary.strip():
        lines.append(_limit_sentences(summary.strip(), limit=2))

    memory_insights = mapping.get("insights", [])
    if isinstance(memory_insights, list) and memory_insights:
        lines.append("Memory patterns:")
        for insight in memory_insights[:5]:
            if isinstance(insight, str) and insight.strip():
                lines.append(f"- {insight.strip().rstrip('.')}")

    content_insights = mapping.get("content_insights", [])
    if isinstance(content_insights, list) and content_insights:
        lines.append("Preference notes:")
        for insight in content_insights[:8]:
            if isinstance(insight, str) and insight.strip():
                lines.append(f"- {insight.strip().rstrip('.')}")

    top_commands = mapping.get("top_commands", [])
    if isinstance(top_commands, list) and top_commands:
        lines.append("Top commands:")
        for item in top_commands[:3]:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            name, count = item
            if isinstance(name, str) and isinstance(count, int):
                lines.append(f"- {name} ({count} uses)")

    return lines


def _limit_sentences(text: str, *, limit: int) -> str:
    normalized = " ".join(text.split())
    if not normalized:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", normalized)
    if len(parts) <= limit:
        return normalized
    return " ".join(parts[:limit]).rstrip() + "…"


def to_response(result: Any) -> JSONResponse:
    if isinstance(result, JSONResponse):
        return result
    return ok(result)


def run_command(func: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> JSONResponse:
    try:
        result = func(*args, **kwargs)
        return to_response(result)
    except PlutoError as exc:
        logger.warning("Command failed: %s", exc.message)
        return error(_friendly_error_message(exc.message), data=exc.data)
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unhandled error")
        return error(_friendly_error_message(str(exc)))


def json_command(func: Callable[P, R]) -> Callable[P, JSONResponse]:
    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> JSONResponse:
        return run_command(func, *args, **kwargs)

    return wrapper


def build_metadata() -> dict[str, Any]:
    return {
        "package": "pluto",
        "version": __version__,
    }


def _friendly_error_message(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return "Pluto ran into issues, try again."

    lowered = text.lower()
    if "could not create image from display" in lowered:
        return (
            "Screenshot failed because macOS blocked display capture. "
            "Enable Screen Recording permission for your terminal app and retry."
        )
    if "can’t get application" in lowered or "can't get application" in lowered:
        return (
            "macOS automation could not access the target app. "
            "Open the app once, grant Automation permission, and retry."
        )
    if "connection invalid error for service com.apple.hiservices-xpcservice" in lowered:
        return (
            "macOS automation is currently unavailable for this command. "
            "Retry after opening the target app and checking Automation permissions."
        )
    if "invalid date and time date" in lowered:
        return "I couldn’t parse that date/time. Try an explicit value like 'April 18, 2026 9:00 AM'."

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines:
        return lines[-1]
    return text
