from __future__ import annotations

from pathlib import Path

from pluto.ai.agent import register as register_ai_commands
from pluto.ai.planner import AgentContext, Planner
from pluto.files import commands as file_commands
from pluto.core.models import ok
from pluto.core.registry import CommandRegistry


class _StubAgent:
    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []

    def run(self, query: str, *, dry_run: bool = False):
        self.calls.append((query, dry_run))
        return ok({"answer": "ok"}, message="ok")


class _StubLlm:
    name = "stub"


def test_ask_dispatch_uses_real_false_default(monkeypatch) -> None:
    registry = CommandRegistry()
    agent = _StubAgent()
    monkeypatch.setattr("pluto.ai.agent.build_agent", lambda _registry: agent)

    register_ai_commands(registry)

    response = registry.dispatch("ask", emit=False, log=False, query="search for file demo-codex")

    assert response.status.value == "ok"
    assert agent.calls == [("search for file demo-codex", False)]


def test_search_planner_does_not_force_a_root_for_generic_file_search() -> None:
    planner = Planner(_StubLlm())
    context = AgentContext(
        recent_memory=[],
        recent_usage={},
        preferences="",
        available_commands=["files.search"],
        available_workflows=[],
        available_aliases=[],
    )

    plan = planner._heuristic_plan("search for file demo-codex", context)
    search_action = next(action for action in plan.actions if action.command == "files.search")

    assert search_action.args["query"] == "demo-codex"
    assert search_action.args["limit"] == 5
    assert "root" not in search_action.args


def test_file_search_defaults_to_priority_roots(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_search_roots(roots, *, query, kind, limit):
        captured["roots"] = [str(root) for root in roots]
        captured["query"] = query
        captured["kind"] = kind
        captured["limit"] = limit
        return ([{"path": Path("/tmp/demo-codex.txt"), "kind": "file"}], "rg")

    monkeypatch.setattr(file_commands, "_search_roots", fake_search_roots)

    response = file_commands.search("demo-codex")

    assert response.status.value == "ok"
    assert captured["roots"] == [
        str(Path.home() / "Downloads"),
        str(Path.home() / "Documents"),
        str(Path.home() / "Desktop"),
        str(Path.home()),
    ]
    assert captured["query"] == "demo-codex"
    assert captured["kind"] == "both"
    assert captured["limit"] == 5
