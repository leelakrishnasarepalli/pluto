from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import typer

from pluto.core.errors import NotFoundError, ValidationError
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry

_ALIAS_RE = re.compile(r"^\s*-\s*([^:]+):\s*(https?://\S+)\s*$")


def default_url_path() -> Path:
    override = os.environ.get("PLUTO_URLS_PATH")
    if override:
        return Path(override).expanduser()
    return (Path.cwd() / "data" / "url.md").expanduser()


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ValidationError("URL browser controls are only available on macOS.")


def _run(command: list[str]) -> str:
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    output = (result.stdout or "").strip()
    error_output = (result.stderr or "").strip()
    if result.returncode != 0:
        raise ValidationError(error_output or output or "Command failed.")
    return output


def _parse_url_markdown(path: Path) -> tuple[dict[str, str], list[str]]:
    aliases: dict[str, str] = {}
    issues: list[str] = []
    for index, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ALIAS_RE.match(raw_line)
        if not match:
            issues.append(f"line {index}: ignored malformed entry")
            continue
        alias = match.group(1).strip().lower()
        url = match.group(2).strip()
        if not alias:
            issues.append(f"line {index}: alias cannot be empty")
            continue
        aliases[alias] = url
    return aliases, issues


def _load_aliases(path: Path | None = None) -> tuple[Path, dict[str, str], list[str]]:
    resolved = (path or default_url_path()).expanduser()
    if not resolved.exists():
        raise NotFoundError(f"URL alias file '{resolved}' was not found.")
    aliases, issues = _parse_url_markdown(resolved)
    return resolved, aliases, issues


def list_urls(path: Path | None = typer.Option(None, "--path", help="Override path to url.md.")) -> JSONResponse:
    resolved, aliases, issues = _load_aliases(path)
    items = [{"alias": alias, "url": url} for alias, url in sorted(aliases.items())]
    return ok(
        {
            "path": resolved,
            "count": len(items),
            "items": items,
            "issues": issues,
        },
        message=f"I found {len(items)} URL aliases.",
    )


def open_url(
    alias: str | None = typer.Option(None, "--alias", help="Alias in url.md to open in Chrome."),
    url: str | None = typer.Option(None, "--url", help="Raw URL to open in Chrome."),
    path: Path | None = typer.Option(None, "--path", help="Override path to url.md."),
) -> JSONResponse:
    _require_macos()
    if not alias and not url:
        raise ValidationError("Provide either --alias or --url.")
    if alias and url:
        raise ValidationError("Provide only one of --alias or --url.")

    resolved_alias = None
    resolved_path = None
    issues: list[str] = []
    target = ""
    if alias:
        resolved_path, aliases, issues = _load_aliases(path)
        resolved_alias = alias.strip().lower()
        target = aliases.get(resolved_alias, "")
        if not target:
            raise NotFoundError(f"Alias '{resolved_alias}' was not found in {resolved_path}.")
    else:
        target = (url or "").strip()
        if not target.startswith(("http://", "https://")):
            raise ValidationError("URL must start with http:// or https://")

    _run(["open", "-a", "Google Chrome", target])
    return ok(
        {
            "browser": "Google Chrome",
            "alias": resolved_alias,
            "url": target,
            "path": resolved_path,
            "issues": issues,
        },
        message=f"I opened {target} in Chrome.",
    )


def register(registry: CommandRegistry) -> None:
    registry.group("urls", help="Open Chrome URLs from url.md aliases.")
    registry.command("list", list_urls, group="urls", help="List URL aliases from url.md.")
    registry.command("open", open_url, group="urls", help="Open a URL alias or raw URL in Chrome.")

