from __future__ import annotations

from pathlib import Path

from pluto.ai.planner import AgentContext, Planner
from pluto.core.jsonio import _render_assistant_lines
from pluto.core.models import ok
from pluto.memory.manager import MemoryManager
from pluto.preferences.engine import PreferencesEngine
from pluto.preferences.analyzer import analyze_preferences_content


class _StubLlm:
    name = "stub"


def test_preferences_content_analysis_extracts_style_and_notes() -> None:
    content = (
        "# Pluto Soul\n\n"
        "## Soul\n\n"
        "- Warm, conversational, and direct.\n"
        "- Proactive: surface the next step when it helps.\n\n"
        "## Notes\n\n"
        "- I like concise answers.\n"
        "- I prefer practical steps.\n"
    )

    analysis = analyze_preferences_content(content)

    assert any("Style preferences" in insight for insight in analysis.insights)
    assert any("Response guidance" in insight for insight in analysis.insights)
    assert any("Note: I like concise answers." in insight for insight in analysis.insights)
    assert any("Note: I prefer practical steps." in insight for insight in analysis.insights)


def test_preferences_content_analysis_infers_sport_preference() -> None:
    content = (
        "# Pluto Soul\n\n"
        "## Notes\n\n"
        "- i play cricket\n"
    )

    analysis = analyze_preferences_content(content)

    assert analysis.insights[0] == "You like to play cricket."


def test_planner_routes_like_questions_to_preferences_analysis() -> None:
    planner = Planner(_StubLlm())
    context = AgentContext(
        recent_memory=[],
        recent_usage={},
        preferences="",
        available_commands=["prefs.analyze"],
        available_workflows=[],
        available_aliases=[],
    )

    plan = planner._heuristic_plan("what do i like?", context)

    assert any(action.command == "prefs.analyze" for action in plan.actions)


def test_preferences_analysis_renders_preference_notes() -> None:
    response = ok(
        {
            "path": "/tmp/preferences.md",
            "analyzed_entries": 4,
            "insight_count": 1,
            "summary": "I reviewed 4 memory entries and your preferences file. Style preferences: warm, conversational, and direct. I found 1 memory patterns.",
            "insights": ["User frequently runs cpu (4 times)."],
            "content_insights": [
                "Style preferences: warm, conversational, and direct.",
                "Note: I like concise answers.",
            ],
            "top_commands": [("cpu", 4)],
        },
        message="I reviewed 4 memory entries and your preferences file.",
    )

    lines = _render_assistant_lines(response)

    assert any(line.startswith("I reviewed 4 memory entries") for line in lines)
    assert "Memory patterns:" in lines
    assert "Preference notes:" in lines
    assert "- Note: I like concise answers" in lines
    assert "- Style preferences: warm, conversational, and direct" in lines


def test_preferences_add_preserves_notes_before_learned_patterns(tmp_path: Path) -> None:
    prefs_path = tmp_path / "preferences.md"
    prefs_path.write_text(
        "# Pluto Soul\n\n"
        "## Soul\n\n"
        "- Warm, conversational, and direct.\n\n"
        "## Learned Patterns\n\n"
        "Pluto keeps these patterns live and updates them as usage changes.\n",
        encoding="utf-8",
    )

    engine = PreferencesEngine(path=prefs_path, memory=MemoryManager())
    engine.append_text("i play cricket")
    engine.append_analysis(engine.analyze_memory())

    content = prefs_path.read_text(encoding="utf-8")

    assert "## Notes" in content
    assert "i play cricket" in content
    assert content.index("## Notes") < content.index("## Learned Patterns")
