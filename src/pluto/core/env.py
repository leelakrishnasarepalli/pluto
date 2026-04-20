from __future__ import annotations

import os
from pathlib import Path


def default_env_path() -> Path:
    override = os.environ.get("PLUTO_ENV_FILE")
    if override:
        return Path(override).expanduser()
    return Path.cwd() / ".env"


def load_environment(path: Path | None = None) -> Path:
    env_path = (path or default_env_path()).expanduser()
    if not env_path.exists():
        return env_path

    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if not key or key.startswith("export "):
            key = key.removeprefix("export ").strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value
    return env_path
