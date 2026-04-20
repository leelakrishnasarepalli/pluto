from __future__ import annotations

from pluto.core.jsonio import _render_assistant_lines
from pluto.core.models import ok


def test_preferences_show_renders_excerpt_contents() -> None:
    response = ok(
        {
            "path": "/tmp/preferences.md",
            "length": 3,
            "content": "# Pluto Soul\n\n- Warm and direct.\n",
        },
        message="Here are your saved preferences.",
    )

    lines = _render_assistant_lines(response)

    assert lines[0] == "Here are your saved preferences."
    assert "Preferences file: /tmp/preferences.md" in lines
    assert "Content:" in lines
    assert "# Pluto Soul" in lines
    assert "- Warm and direct." in lines
