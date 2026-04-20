from __future__ import annotations

import click
import json
import re
import typer

from pluto.ai.llm import LLMError, default_llm
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry
from pluto.preferences.analyzer import PreferenceAnalysis, PreferenceContentAnalysis
from pluto.preferences.engine import PreferencesEngine


def _section_lines(text: str, heading: str) -> list[str]:
    pattern = rf"(?ms)^##\s+{re.escape(heading)}\s*$\n(.*?)(?=^##\s+|\Z)"
    lines: list[str] = []
    for match in re.finditer(pattern, text):
        body = match.group(1)
        lines.extend(line.strip() for line in body.splitlines() if line.strip())
    return lines


def _subsection_lines(text: str, heading: str) -> list[str]:
    pattern = rf"(?ms)^###\s+{re.escape(heading)}\s*$\n(.*?)(?=^###\s+|^##\s+|\Z)"
    match = re.search(pattern, text)
    if not match:
        return []
    body = match.group(1)
    return [line.strip() for line in body.splitlines() if line.strip()]


def _strip_bullet_prefix(value: str) -> str:
    return re.sub(r"^\s*[-*]\s*", "", value).strip()


def _rule_based_preference_answer(
    question: str,
    *,
    memory_analysis: PreferenceAnalysis,
    content_analysis: PreferenceContentAnalysis,
) -> str | None:
    lowered = question.lower().strip()
    notes = [item.strip().lower() for item in content_analysis.sections.get("Notes", []) if isinstance(item, str) and item.strip()]

    if "diet coke" in lowered:
        has_note = any("diet coke" in note for note in notes)
        if has_note:
            return "Yes, your saved notes say you drink diet coke."
        return "I could not find a saved note that says you drink diet coke."

    count_command_match = re.search(r"how many times(?:\s+did\s+i)?\s+use\s+([a-z0-9_.-]+)(?:\s+command)?", lowered)
    if count_command_match:
        command = count_command_match.group(1).strip()
        count = memory_analysis.command_counts.get(command, 0)
        return f"You used `{command}` {count} times in analyzed memory."

    ask_count_match = re.search(r"how many times.*\bask\b", lowered)
    if ask_count_match:
        count = memory_analysis.command_counts.get("ask", 0)
        return f"You used `ask` {count} times in analyzed memory."

    return None


def _llm_preference_answer(
    question: str,
    *,
    deterministic_hint: str | None,
    analyzed_entries: int,
    memory_analysis: PreferenceAnalysis,
    content_analysis: PreferenceContentAnalysis,
) -> str:
    llm = default_llm()
    notes = [item for item in content_analysis.sections.get("Notes", []) if isinstance(item, str)]
    top_commands = sorted(memory_analysis.command_counts.items(), key=lambda item: item[1], reverse=True)[:12]
    top_paths = sorted(memory_analysis.path_counts.items(), key=lambda item: item[1], reverse=True)[:10]
    top_workflows = sorted(memory_analysis.workflow_counts.items(), key=lambda item: item[1], reverse=True)[:10]

    context_payload = {
        "question": question,
        "deterministic_hint": deterministic_hint,
        "analyzed_entries": analyzed_entries,
        "notes": notes,
        "command_counts": memory_analysis.command_counts,
        "top_commands": top_commands,
        "top_paths": top_paths,
        "top_workflows": top_workflows,
        "content_insights": content_analysis.insights,
    }
    messages = [
        {
            "role": "system",
            "content": (
                "Answer the user's question using only the provided preference and usage context. "
                "If deterministic_hint is provided, treat it as trusted and keep its factual content unchanged. "
                "If the answer is present, answer directly and cite exact counts when available. "
                "If missing, say what is missing. Keep to 1-2 short sentences."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(context_payload, ensure_ascii=False),
        },
    ]
    return llm.complete(messages, response_format="text").strip()


def register(registry: CommandRegistry) -> None:
    registry.group("prefs", help="Preferences and usage insights.")

    def show_command(
        summary: bool = typer.Option(
            False,
            "--summary",
            help="Show a compact summary of notes and learned patterns.",
        )
    ) -> JSONResponse:
        engine = PreferencesEngine(memory=registry.memory)
        content = engine.read_text()
        if summary:
            notes = [_strip_bullet_prefix(line) for line in _section_lines(content, "Notes") if line.lstrip().startswith("-")]
            repeated_commands = [_strip_bullet_prefix(line) for line in _subsection_lines(content, "Repeated Commands") if line.lstrip().startswith("-")]
            common_workflows = [_strip_bullet_prefix(line) for line in _subsection_lines(content, "Common Workflows") if line.lstrip().startswith("-")]
            time_windows = [_strip_bullet_prefix(line) for line in _subsection_lines(content, "Time Windows") if line.lstrip().startswith("-")]
            note_count = len(notes)
            if note_count > 0:
                summary_message = f"I found {note_count} saved preference notes. Latest: {notes[-1]}."
            else:
                summary_message = "I did not find any saved preference notes yet."
            return ok(
                {
                    "mode": "summary",
                    "path": engine.path,
                    "length": len(content.splitlines()),
                    "notes": notes,
                    "repeated_commands": repeated_commands[:5],
                    "common_workflows": common_workflows[:5],
                    "time_windows": time_windows[:5],
                },
                message=summary_message,
            )

        return ok(
            {
                "path": engine.path,
                "length": len(content.splitlines()),
                "content": content,
            },
            message="Here are your saved preferences.",
        )

    def add_command(text: str = typer.Argument("", help="Preference text to append.")) -> JSONResponse:
        engine = PreferencesEngine(memory=registry.memory)
        cleaned = text.strip()
        if not cleaned:
            cleaned = click.prompt("Preference text", default="", show_default=False).strip()
        if not cleaned:
            return ok(
                {
                    "path": engine.path,
                },
                message="I didn’t add anything because no preference text was provided.",
            )
        engine.append_text(cleaned)
        return ok(
            {
                "path": engine.path,
                "text": cleaned,
            },
            message="I added that preference.",
        )

    def analyze_command(
        question: str | None = typer.Option(
            None,
            "--question",
            "-q",
            help="Optional question to answer from preferences and learned patterns.",
        )
    ) -> JSONResponse:
        engine = PreferencesEngine(memory=registry.memory)
        memory_analysis = engine.analyze_memory()
        content_analysis = engine.analyze_content()
        analyzed_entries = sum(memory_analysis.command_counts.values())
        engine.append_analysis(memory_analysis)
        top_commands = sorted(memory_analysis.command_counts.items(), key=lambda item: item[1], reverse=True)[:3]
        top_paths = sorted(memory_analysis.path_counts.items(), key=lambda item: item[1], reverse=True)[:3]
        top_workflows = sorted(memory_analysis.workflow_counts.items(), key=lambda item: item[1], reverse=True)[:3]
        top_command_text = ""
        if top_commands:
            name, count = top_commands[0]
            if isinstance(name, str) and name.strip() and isinstance(count, int):
                top_command_text = f"Top command: {name.strip()} ({count} uses)."
        summary = f"I reviewed {analyzed_entries} memory entries and your preferences file."
        if content_analysis.insights:
            summary = f"{summary} {content_analysis.insights[0]}"
        summary = f"{summary} I found {len(memory_analysis.insights)} memory patterns."
        if top_command_text:
            summary = f"{summary} {top_command_text}"

        answer = ""
        asked_question = question.strip() if isinstance(question, str) else ""
        if asked_question:
            deterministic_hint = _rule_based_preference_answer(
                asked_question,
                memory_analysis=memory_analysis,
                content_analysis=content_analysis,
            )
            try:
                answer = _llm_preference_answer(
                    asked_question,
                    deterministic_hint=deterministic_hint,
                    analyzed_entries=analyzed_entries,
                    memory_analysis=memory_analysis,
                    content_analysis=content_analysis,
                )
            except LLMError:
                answer = deterministic_hint or "I analyzed your preferences and usage, but I could not produce a direct answer right now."
            if answer:
                summary = answer
        return ok(
            {
                "path": engine.path,
                "analyzed_entries": analyzed_entries,
                "insight_count": len(memory_analysis.insights),
                "summary": summary,
                "answer": answer if answer else None,
                "question": asked_question if asked_question else None,
                "insights": memory_analysis.insights,
                "content_insights": content_analysis.insights,
                "command_counts": memory_analysis.command_counts,
                "path_counts": memory_analysis.path_counts,
                "workflow_counts": memory_analysis.workflow_counts,
                "top_commands": top_commands,
                "top_paths": top_paths,
                "top_workflows": top_workflows,
            },
            message=summary,
        )

    registry.command("show", show_command, group="prefs", help="Show saved preferences.")
    registry.command("add", add_command, group="prefs", help="Append a preference note.")
    registry.command("analyze", analyze_command, group="prefs", help="Analyze memory logs for patterns.")
