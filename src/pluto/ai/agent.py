from __future__ import annotations

from dataclasses import dataclass
from collections import Counter
from typing import Any

import typer

from pluto.ai.executor import Executor
from pluto.ai.llm import PreferencesAwareLLM, default_llm
from pluto.ai.planner import AgentContext, Planner
from pluto.core.errors import ValidationError
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry
from pluto.preferences.engine import PreferencesEngine


@dataclass(slots=True)
class PlutoAgent:
    registry: CommandRegistry
    planner: Planner
    executor: Executor
    preferences: PreferencesEngine

    def run(self, query: str, *, dry_run: bool = False) -> JSONResponse:
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ValidationError("Query cannot be empty.")

        recent_memory = self.registry.memory.read_recent(8)
        recent_usage = self._build_recent_usage()
        preferences_text = self.preferences.read_text()
        context = AgentContext(
            recent_memory=recent_memory,
            recent_usage=recent_usage,
            preferences=preferences_text,
            available_commands=sorted(self.registry.handlers.keys()),
            available_workflows=[item["name"] for item in self.registry.workflows.list_workflows()],
            available_aliases=self.registry.aliases.list_aliases(),
        )
        plan = self.planner.plan(cleaned_query, context)
        if dry_run:
            executed_steps: list[dict[str, Any]] = []
            summary = self._dry_run_summary(plan)
        else:
            executed_steps = [step.to_dict() for step in self.executor.execute(plan)]
            summary = self.planner.summarize(cleaned_query, plan, executed_steps, context)
        return ok(
            {
                "query": cleaned_query,
                "dry_run": dry_run,
                "answer": summary,
                "plan": plan.to_dict(),
                "executed_steps": executed_steps,
                "context": {
                    "recent_commands": [entry.get("command") for entry in recent_memory],
                    "memory_sample_count": len(recent_memory),
                    "recent_usage": recent_usage,
                    "preferences_path": self.preferences.path,
                    "preferences_excerpt": preferences_text[-500:],
                },
            },
            message=summary,
        )

    @staticmethod
    def _dry_run_summary(plan: Any) -> str:
        actions = getattr(plan, "actions", [])
        action_parts = []
        for action in actions:
            command = getattr(action, "command", "unknown")
            action_parts.append(command)
        if not action_parts:
            return "I don’t have a useful plan yet."
        joined = ", ".join(action_parts[:4])
        suffix = " and more." if len(action_parts) > 4 else "."
        return f"Here’s the plan I’d use: {joined}{suffix}"

    def _build_recent_usage(self) -> dict[str, Any]:
        entries = self.registry.memory.read_since(24, limit=200)
        command_counts = Counter(
            entry.get("command")
            for entry in entries
            if isinstance(entry.get("command"), str)
        )
        top_commands = [
            {"command": command, "count": count}
            for command, count in command_counts.most_common(8)
        ]
        return {
            "window_hours": 24,
            "sample_count": len(entries),
            "command_counts": dict(command_counts),
            "top_commands": top_commands,
        }


def build_agent(registry: CommandRegistry) -> PlutoAgent:
    preferences = PreferencesEngine(memory=registry.memory)
    return PlutoAgent(
        registry=registry,
        planner=Planner(PreferencesAwareLLM(default_llm(), preferences)),
        executor=Executor(registry),
        preferences=preferences,
    )


def register(registry: CommandRegistry) -> None:
    agent = build_agent(registry)

    def ask_handler(query: str, dry_run: bool = False) -> JSONResponse:
        return agent.run(query, dry_run=dry_run)

    def ask_command(
        query: str = typer.Argument(..., help="Natural language question or request."),
        dry_run: bool = typer.Option(False, "--dry-run", "--plan-only", help="Show the plan without executing commands."),
    ) -> None:
        registry.dispatch("ask", emit=True, log=True, query=query, dry_run=dry_run)

    registry.handlers["ask"] = ask_handler
    registry.commands.append("ask")
    registry.app.command("ask", help="Plan and execute a natural-language request.")(ask_command)
