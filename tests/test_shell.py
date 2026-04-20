from __future__ import annotations

from pluto.core.registry import CommandRegistry
from pluto.core.shell import PlutoShell
from pluto.core.models import ok


def test_shell_routes_command_like_input_through_ask(monkeypatch) -> None:
    registry = CommandRegistry()
    shell = PlutoShell(registry)

    captured: dict[str, object] = {}

    def fake_dispatch(command_key: str, *args, **kwargs):
        captured["command_key"] = command_key
        captured["kwargs"] = kwargs
        return ok({"answer": "ok"}, message="ok")

    monkeypatch.setattr(shell, "_append_history", lambda _line: None)
    monkeypatch.setattr(registry, "dispatch", fake_dispatch)

    result = shell._handle_line("cpu")

    assert result.command == "ask"
    assert result.succeeded is True
    assert captured["command_key"] == "ask"
    assert captured["kwargs"]["query"] == "cpu"


def test_shell_accepts_optional_ask_prefix(monkeypatch) -> None:
    registry = CommandRegistry()
    shell = PlutoShell(registry)

    captured: dict[str, object] = {}

    def fake_dispatch(command_key: str, *args, **kwargs):
        captured["command_key"] = command_key
        captured["kwargs"] = kwargs
        return ok({"answer": "ok"}, message="ok")

    monkeypatch.setattr(shell, "_append_history", lambda _line: None)
    monkeypatch.setattr(registry, "dispatch", fake_dispatch)

    result = shell._handle_line("ask open the calendar app")

    assert result.command == "ask"
    assert result.succeeded is True
    assert captured["command_key"] == "ask"
    assert captured["kwargs"]["query"] == "open the calendar app"
