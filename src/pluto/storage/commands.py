from __future__ import annotations

import subprocess
import sys
import os
from os import walk
from pathlib import Path
from shutil import which
from typing import Annotated, Any

import typer

from pluto.core.errors import NotFoundError, ValidationError
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ValidationError("Storage insights are optimized for macOS.")


def _normalize_path(value: Path | str | None) -> Path:
    if value is None:
        return default_storage_root()
    return value if isinstance(value, Path) else Path(value)


def default_storage_root() -> Path:
    override = os.environ.get("PLUTO_STORAGE_ROOT")
    if override:
        return Path(override).expanduser()
    return Path.home()


def _resolve_command(name: str) -> str:
    resolved = which(name)
    if resolved:
        return resolved
    raise ValidationError(f"Required command '{name}' is not available on this system.")


def _run(command: list[str]) -> str:
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise ValidationError(f"Command '{command[0]}' is not available on this system.") from exc
    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        stdout = (result.stdout or "").strip()
        raise ValidationError(stderr or stdout or f"Command '{command[0]}' failed.")
    return (result.stdout or "").strip()


def _run_du_tolerant(command: list[str]) -> tuple[str, list[str]]:
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise ValidationError(f"Command '{command[0]}' is not available on this system.") from exc

    stdout = (result.stdout or "").strip()
    stderr_lines = [line.strip() for line in (result.stderr or "").splitlines() if line.strip()]
    if result.returncode == 0:
        return stdout, stderr_lines

    # `du` commonly returns non-zero when some paths are restricted.
    # Keep partial output and surface warnings rather than failing hard.
    if stdout and all("operation not permitted" in line.lower() for line in stderr_lines):
        return stdout, stderr_lines

    stderr = "\n".join(stderr_lines).strip()
    raise ValidationError(stderr or stdout or f"Command '{command[0]}' failed.")


def _human_bytes(size: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f}{unit}" if unit != "B" else f"{int(value)}B"
        value /= 1024
    return f"{size}B"


_EXCLUDED_SUFFIXES = {
    ".raw",
    ".dmg",
    ".img",
    ".iso",
    ".sparseimage",
    ".sparsebundle",
    ".vmdk",
    ".qcow2",
    ".vhd",
    ".vhdx",
    ".ova",
}

_EXCLUDED_PATH_PARTS = {
    "com.docker.docker",
    "VirtualBox VMs",
    "Parallels",
    "VMware",
}

_PRUNED_DIR_NAMES = {
    ".git",
    ".svn",
    ".hg",
    ".venv",
    "__pycache__",
    "node_modules",
}


def _is_regular_user_file(path: Path) -> bool:
    if path.suffix.lower() in _EXCLUDED_SUFFIXES:
        return False
    parts = {part for part in path.parts}
    if any(part in parts for part in _EXCLUDED_PATH_PARTS):
        return False
    return True


def _collect_largest_files(root: Path, limit: int) -> tuple[list[dict[str, Any]], int]:
    files: list[dict[str, Any]] = []
    excluded = 0
    for current_root, dirnames, filenames in walk(root):
        current_path = Path(current_root)
        dirnames[:] = [
            dirname
            for dirname in dirnames
            if dirname not in _PRUNED_DIR_NAMES
            and dirname not in _EXCLUDED_PATH_PARTS
        ]
        for filename in filenames:
            item = current_path / filename
            try:
                stat_result = item.stat()
            except OSError:
                continue
            if not _is_regular_user_file(item):
                excluded += 1
                continue
            files.append(
                {
                    "path": item,
                    "size_bytes": stat_result.st_size,
                    "size_human": _human_bytes(stat_result.st_size),
                }
            )
    files.sort(key=lambda entry: entry["size_bytes"], reverse=True)
    return files[:limit], excluded


def largest_files(
    path: Annotated[Path | None, typer.Option("--path", help="Root path to scan for files.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="Number of files to show.")] = 20,
) -> JSONResponse:
    _require_macos()
    root = _normalize_path(path).expanduser()
    if not root.exists():
        raise NotFoundError(f"Path '{root}' does not exist.")
    if not root.is_dir():
        raise ValidationError(f"Path '{root}' is not a directory.")

    files, excluded_count = _collect_largest_files(root, limit)
    top_file = files[0] if files else None
    return ok(
        {
            "path": root,
            "count": len(files),
            "limit": limit,
            "files": files,
            "top_file": top_file,
            "excluded_count": excluded_count,
        },
        message=(
            f"Found {len(files)} largest files under {root}."
            if files
            else f"No files were found under {root}."
        ),
    )


def _parse_df(output: str) -> dict[str, Any]:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if len(lines) < 2:
        return {"raw_output": output}
    headers = lines[0].split()
    values = lines[1].split()
    if len(values) > len(headers):
        values = values[: len(headers) - 1] + [" ".join(values[len(headers) - 1 :])]
    row = dict(zip(headers, values))
    return {"row": row, "raw_output": output}


def _parse_du(output: str, root: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split("\t", 1)
        if len(parts) != 2:
            parts = stripped.split(maxsplit=1)
        if len(parts) != 2:
            continue
        size_kb_raw, path_raw = parts
        try:
            size_kb = int(size_kb_raw.strip())
        except ValueError:
            continue
        path_value = Path(path_raw.strip()).expanduser()
        entries.append(
            {
                "path": path_value,
                "size_kb": size_kb,
                "size_bytes": size_kb * 1024,
                "size_human": _human_bytes(size_kb * 1024),
            }
        )
    entries.sort(key=lambda entry: entry["size_bytes"], reverse=True)
    if root.exists():
        entries = [entry for entry in entries if entry["path"] != root]
    return entries


def _summarize_top_level_directories(root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    if not root.exists() or not root.is_dir():
        return [], []

    targets = [
        root / "Downloads",
        root / "Documents",
        root / "Desktop",
        root / "Pictures",
        root / "Movies",
    ]
    results: list[dict[str, Any]] = []
    warnings: list[str] = []
    du_cmd = _resolve_command("du")
    for target in targets:
        if not target.exists() or not target.is_dir():
            continue
        output, issues = _run_du_tolerant([du_cmd, "-sk", str(target)])
        warnings.extend(issues)
        first_line = ""
        for line in output.splitlines():
            stripped = line.strip()
            if stripped:
                first_line = stripped
                break
        if not first_line:
            continue
        parts = first_line.split("\t", 1)
        if len(parts) != 2:
            parts = first_line.split(maxsplit=1)
        if len(parts) != 2:
            continue
        try:
            size_kb = int(parts[0].strip())
        except ValueError:
            continue
        results.append(
            {
                "name": target.name,
                "path": target,
                "size_kb": size_kb,
                "size_bytes": size_kb * 1024,
                "size_human": _human_bytes(size_kb * 1024),
            }
        )
    results.sort(key=lambda item: int(item.get("size_bytes", 0)), reverse=True)
    return results, warnings


def breakdown(
    path: Annotated[Path | None, typer.Option("--path", help="Directory to analyze.")] = None,
    depth: Annotated[int, typer.Option("--depth", "-d", min=0, help="Directory depth for du.")] = 1,
) -> JSONResponse:
    _require_macos()
    root = _normalize_path(path).expanduser()
    if not root.exists():
        raise NotFoundError(f"Path '{root}' does not exist.")
    if root.is_file():
        root = root.parent

    df = _parse_df(_run([_resolve_command("df"), "-kP", str(root)]))
    du_output, du_warnings = _run_du_tolerant([_resolve_command("du"), "-k", "-x", "-d", str(depth), str(root)])
    du = _parse_du(du_output, root)
    top_directory = du[0] if du else None
    top_level, top_level_warnings = _summarize_top_level_directories(root)
    warnings = du_warnings + top_level_warnings
    warning_count = len(warnings)
    return ok(
        {
            "path": root,
            "filesystem": df,
            "directories": du,
            "count": len(du),
            "top_directory": top_directory,
            "top_level_directories": top_level,
            "warnings": warnings,
            "warning_count": warning_count,
        },
        message=(
            f"Analyzed {len(du)} directories under {root}."
            if du
            else f"No directory usage data was collected for {root}."
        ),
    )


def register(registry: CommandRegistry) -> None:
    registry.group("storage", help="Disk breakdown and file size insights.")
    registry.command("largest-files", largest_files, group="storage", help="Show the largest files under a path.")
    registry.command("breakdown", breakdown, group="storage", help="Show disk and directory usage.")
