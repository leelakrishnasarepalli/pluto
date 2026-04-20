from __future__ import annotations

import os
import subprocess
import re
from shutil import which
from pathlib import Path

import typer

from pluto.core.errors import NotFoundError, ValidationError
from pluto.core.models import JSONResponse, ok


_DEFAULT_SEARCH_ROOTS = ("Downloads", "Documents", "Desktop")


def _normalize_path(value: Path | str) -> Path:
    return value if isinstance(value, Path) else Path(value)


def _search_with_rg(root: Path, query: str, kind: str) -> list[dict[str, object]]:
    command = ["rg", "--hidden", "--glob", "!.git", "--files-with-matches", query, str(root)]
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr.strip() or "rg search failed")
    matches = [Path(line.strip()) for line in result.stdout.splitlines() if line.strip()]
    scored = [_decorate_match(match, query, kind="file", source="content") for match in matches]
    return _rank_and_filter_matches(scored, query=query, kind=kind)


def _search_with_pathlib(root: Path, query: str, kind: str) -> list[dict[str, object]]:
    matches: list[dict[str, object]] = []
    lowered = query.lower()
    for item in root.rglob("*"):
        if lowered in item.name.lower():
            matches.append(
                _decorate_match(
                    item,
                    query,
                    kind="file" if item.is_file() else "directory",
                    source="name",
                )
            )
            continue
        if item.is_file():
            try:
                text = item.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if lowered in text.lower():
                matches.append(_decorate_match(item, query, kind="file", source="content"))
    return _rank_and_filter_matches(matches, query=query, kind=kind)


def search(query: str, root: Path | None = None, limit: int = 5, kind: str = "both") -> JSONResponse:
    """Search for files by name or content."""
    if not query.strip():
        raise ValidationError("Search query cannot be empty.")
    if not isinstance(limit, int) or limit <= 0:
        limit = 5
    kind = _normalize_kind(kind)
    search_roots = [_normalize_path(root).expanduser()] if root is not None else _default_search_roots()
    matches, strategy = _search_roots(search_roots, query=query, kind=kind, limit=limit)

    return ok(
        {
            "query": query,
            "root": search_roots[0] if len(search_roots) == 1 else None,
            "searched_roots": search_roots,
            "strategy": strategy,
            "kind": kind,
            "count": len(matches[:limit]),
            "limit": limit,
            "total_matches": len(matches),
            "matches": matches[:limit],
        },
        message=f"File search completed. I found {len(matches[:limit])} locations.",
    )


def _default_search_roots() -> list[Path]:
    home = Path.home()
    roots = [home / name for name in _DEFAULT_SEARCH_ROOTS]
    roots.append(home)
    return roots


def _search_roots(roots: list[Path], *, query: str, kind: str, limit: int) -> tuple[list[dict[str, object]], str]:
    matches: list[dict[str, object]] = []
    seen: set[str] = set()
    strategy = "rg"

    for root in roots:
        if not root.exists():
            continue
        if not root.is_dir():
            raise ValidationError(f"Search root '{root}' is not a directory.")
        try:
            root_matches = _search_with_rg(root, query, kind)
        except FileNotFoundError:
            root_matches = _search_with_pathlib(root, query, kind)
            strategy = "pathlib"
        except RuntimeError:
            root_matches = _search_with_pathlib(root, query, kind)
            strategy = "pathlib"

        for item in root_matches:
            path = str(item.get("path") or "")
            if not path or path in seen:
                continue
            seen.add(path)
            matches.append(item)
            if len(matches) >= limit:
                return matches, strategy

    return matches, strategy


def _normalize_kind(kind: str) -> str:
    value = (kind or "both").strip().lower()
    if value in {"file", "files"}:
        return "file"
    if value in {"dir", "dirs", "directory", "directories"}:
        return "directory"
    return "both"


def _decorate_match(path: Path, query: str, *, kind: str, source: str) -> dict[str, object]:
    lowered = query.lower().strip()
    name = path.name.lower()
    score = 10
    if lowered == name or lowered == path.stem.lower():
        score = 100
    elif lowered and lowered in name:
        score = 90
    elif any(term and term in name for term in re.split(r"[\s,.;:_/\\-]+", lowered) if len(term) > 1):
        score = 80
    elif lowered and lowered in str(path).lower():
        score = 50
    if source == "content":
        score -= 15
    return {"path": path, "kind": kind, "source": source, "score": score}


def _rank_and_filter_matches(matches: list[dict[str, object]], *, query: str, kind: str) -> list[dict[str, object]]:
    filtered = _filter_matches(matches, kind=kind)
    filtered.sort(
        key=lambda item: (
            -(int(item.get("score") or 0)),
            len(Path(str(item.get("path") or "")).parts),
            str(item.get("path") or ""),
        ),
    )
    return filtered


def _filter_matches(matches: list[dict[str, object]], *, kind: str) -> list[dict[str, object]]:
    if kind == "both":
        return matches
    return [item for item in matches if item.get("kind") == kind]


def _find_first_path(query: str | None = None, root: Path | None = None) -> Path | None:
    search_roots = []
    if root is not None:
        search_roots.append(_normalize_path(root).expanduser())
    else:
        search_roots.extend([Path.cwd(), Path.home(), Path("/")])

    lowered = query.lower().strip() if isinstance(query, str) else ""
    search_terms = [lowered] if lowered else []
    if lowered:
        search_terms.extend(
            term
            for term in re.split(r"[\s,.;:_/\\-]+", lowered)
            if len(term.strip()) > 2 and term not in search_terms
        )
    seen: set[str] = set()
    for search_root in search_roots:
        resolved_root = search_root.expanduser()
        if not resolved_root.exists() or not resolved_root.is_dir():
            continue
        for item in resolved_root.rglob("*"):
            marker = str(item)
            if marker in seen:
                continue
            seen.add(marker)
            if search_terms:
                name = item.name.lower()
                if any(term in name for term in search_terms):
                    return item
            elif item.is_file() or item.is_dir():
                return item
    return None


def open_path(
    path: Path | None = typer.Argument(None, help="Path to open, or omit to search for the first match."),
    query: str | None = typer.Option(None, "--query", help="Search term to locate a file when no path is provided."),
) -> JSONResponse:
    """Open a file or directory in the default macOS application."""
    if path is None:
        path = _find_first_path(query=query)
        if path is None:
            raise NotFoundError("No file or folder could be found to open.")
    path = _normalize_path(path).expanduser()
    if not path.exists():
        raise NotFoundError(f"Path '{path}' does not exist.")

    candidate_commands: list[list[str]]
    if os.name == "posix" and which("open"):
        candidate_commands = [["open", str(path)]]
        if path.is_dir():
            candidate_commands.append(["open", "-a", "/System/Library/CoreServices/Finder.app", str(path)])
        else:
            candidate_commands.append(["open", "-a", "/System/Applications/TextEdit.app", str(path)])
    else:
        candidate_commands = [["xdg-open", str(path)]]

    if which(candidate_commands[0][0]) is None:
        raise ValidationError(f"No opener command found for path '{path}'.")

    last_error = None
    command_used = candidate_commands[0]
    for command in candidate_commands:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode == 0:
            command_used = command
            break
        last_error = result.stderr.strip() or result.stdout.strip() or "Failed to open path."
    else:
        raise ValidationError(last_error or "Failed to open path.")

    return ok(
        {
            "path": path,
            "command": command_used,
        },
        message="Path open request submitted.",
    )


def register(registry: "CommandRegistry") -> None:
    from pluto.core.registry import CommandRegistry

    if not isinstance(registry, CommandRegistry):  # pragma: no cover - defensive guard
        raise TypeError("registry must be a CommandRegistry")

    registry.group("files", help="File search and open commands.")
    registry.command("search", search, group="files", help="Search files by name or content.")
    registry.command("open", open_path, group="files", help="Open a file or folder locally.")
