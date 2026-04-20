from __future__ import annotations

from pathlib import Path

from pluto.ai.llm import PreferencesAwareLLM
from pluto.preferences.engine import PreferencesEngine


class _StubProvider:
    name = "stub"

    def __init__(self) -> None:
        self.calls: list[list[dict[str, str]]] = []

    def complete(self, messages, *, response_format: str = "text", temperature: float = 0.0) -> str:
        self.calls.append(messages)
        return "ok"


def test_preferences_wrapper_injects_live_file_contents(tmp_path: Path) -> None:
    prefs_path = tmp_path / "preferences.md"
    prefs_path.write_text("# Pluto Soul\n\n- First version.\n", encoding="utf-8")
    engine = PreferencesEngine(path=prefs_path)
    provider = _StubProvider()
    llm = PreferencesAwareLLM(provider, engine)

    llm.complete([{"role": "user", "content": "hello"}])
    first_call = provider.calls[-1]

    assert first_call[0]["role"] == "system"
    assert "First version." in first_call[0]["content"]

    prefs_path.write_text("# Pluto Soul\n\n- Updated version.\n", encoding="utf-8")
    llm.complete([{"role": "user", "content": "hello again"}])
    second_call = provider.calls[-1]

    assert "Updated version." in second_call[0]["content"]
    assert "First version." not in second_call[0]["content"]
