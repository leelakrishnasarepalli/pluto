from __future__ import annotations

import os
import subprocess
from pathlib import Path
from shutil import which
from typing import Any

try:
    import psutil
except Exception:  # pragma: no cover - optional import fallback for constrained environments
    psutil = None  # type: ignore[assignment]

from pluto.core.errors import NotFoundError
from pluto.core.models import JSONResponse, ok


def _normalize_path(value: Path | str | None) -> Path:
    if value is None:
        return Path.cwd()
    return value if isinstance(value, Path) else Path(value)


def cpu() -> JSONResponse:
    """Return CPU usage details."""
    per_core = psutil.cpu_percent(interval=0.1, percpu=True)
    overall = round(sum(per_core) / len(per_core), 1) if per_core else psutil.cpu_percent(interval=None)
    freq = psutil.cpu_freq()
    if overall >= 75:
        message = f"CPU is running hot at {overall:.1f}%."
    elif overall >= 40:
        message = f"CPU looks moderately busy at {overall:.1f}%."
    else:
        message = f"CPU looks calm at {overall:.1f}%."
    return ok(
        {
            "percent": overall,
            "per_core_percent": per_core,
            "logical_cores": psutil.cpu_count(logical=True),
            "physical_cores": psutil.cpu_count(logical=False),
            "frequency_mhz": freq.current if freq else None,
        },
        message=message,
    )


def memory() -> JSONResponse:
    """Return memory usage details."""
    vm = psutil.virtual_memory()
    swap = None
    swap_error = None
    try:
        swap = psutil.swap_memory()
    except OSError as exc:
        swap_error = str(exc) or "Swap statistics are unavailable on this platform."
    if vm.percent >= 80:
        message = f"Memory is tight at {vm.percent:.1f}% usage."
    elif vm.percent >= 50:
        message = f"Memory is moderately used at {vm.percent:.1f}%."
    else:
        message = f"Memory is in good shape at {vm.percent:.1f}%."
    return ok(
        {
            "virtual": {
                "total": vm.total,
                "available": vm.available,
                "used": vm.used,
                "free": vm.free,
                "percent": vm.percent,
            },
            "swap": None
            if swap is None
            else {
                "total": swap.total,
                "used": swap.used,
                "free": swap.free,
                "percent": swap.percent,
            },
            "swap_error": swap_error,
        },
        message=message,
    )


def disk(path: Path | None = None) -> JSONResponse:
    """Return disk usage details for a path or current filesystem."""
    target = _normalize_path(path).expanduser()
    if not target.exists():
        raise NotFoundError(f"Path '{target}' does not exist.")

    usage = psutil.disk_usage(str(target if target.is_dir() else target.parent))
    partitions = []
    for partition in psutil.disk_partitions(all=False):
        if os.name == "posix" and partition.mountpoint.startswith("/"):
            partitions.append(
                {
                    "device": partition.device,
                    "mountpoint": partition.mountpoint,
                    "fstype": partition.fstype,
                    "opts": partition.opts,
                }
            )

    if usage.percent >= 85:
        message = f"Disk usage is high at {usage.percent:.1f}% on {target}."
    elif usage.percent >= 50:
        message = f"Disk usage is moderate at {usage.percent:.1f}% on {target}."
    else:
        message = f"Disk usage looks healthy at {usage.percent:.1f}% on {target}."
    return ok(
        {
            "path": target,
            "used": usage.used,
            "free": usage.free,
            "total": usage.total,
            "percent": usage.percent,
            "partitions": partitions,
        },
        message=message,
    )


def _collect_processes_psutil(limit: int, include_command_line: bool) -> list[dict[str, Any]]:
    if psutil is None:
        return []

    processes: list[dict[str, Any]] = []
    try:
        iterator = psutil.process_iter(["pid", "ppid", "name", "status", "username", "cmdline", "cpu_percent", "memory_percent"])
    except (psutil.Error, PermissionError):
        return []

    try:
        for proc in iterator:
            try:
                info = proc.info
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, PermissionError, psutil.Error):
                continue

            cmdline = info.get("cmdline") or []
            command_line = " ".join(cmdline).strip() if isinstance(cmdline, list) else None
            processes.append(
                {
                    "pid": info.get("pid"),
                    "ppid": info.get("ppid"),
                    "name": info.get("name"),
                    "status": info.get("status"),
                    "username": info.get("username"),
                    "cpu_percent": info.get("cpu_percent"),
                    "memory_percent": round(float(info.get("memory_percent") or 0.0), 2),
                    "command_line": command_line if include_command_line else None,
                }
            )
    except (psutil.Error, PermissionError):
        return []

    processes.sort(
        key=lambda item: (
            float(item.get("cpu_percent") or 0.0),
            float(item.get("memory_percent") or 0.0),
            int(item.get("pid") or 0),
        ),
        reverse=True,
    )
    return processes[:limit]


def _collect_processes_ps(limit: int, include_command_line: bool) -> list[dict[str, Any]]:
    ps_path = which("ps") or "/bin/ps"
    command = [ps_path, "-ax", "-o", "pid=,ppid=,stat=,pcpu=,pmem=,comm="]
    if include_command_line:
        command = [ps_path, "-ax", "-o", "pid=,ppid=,stat=,pcpu=,pmem=,args="]

    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
    except (FileNotFoundError, PermissionError):
        return []

    if result.returncode != 0:
        return []

    processes: list[dict[str, Any]] = []
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 5)
        if len(parts) < 5:
            continue
        pid = _safe_int(parts[0])
        ppid = _safe_int(parts[1])
        stat = parts[2]
        cpu = _safe_float(parts[3])
        mem = _safe_float(parts[4])
        command_line = parts[5].strip() if include_command_line and len(parts) > 5 else None
        processes.append(
            {
                "pid": pid,
                "ppid": ppid,
                "status": stat,
                "cpu_percent": cpu,
                "memory_percent": mem,
                "command_line": command_line,
                "name": Path(command_line.split()[0]).name if command_line else None,
            }
        )

    processes.sort(
        key=lambda item: (
            float(item.get("cpu_percent") or 0.0),
            float(item.get("memory_percent") or 0.0),
            int(item.get("pid") or 0),
        ),
        reverse=True,
    )
    return processes[:limit]


def _safe_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def processes(limit: int = 5, include_command_line: bool = False) -> JSONResponse:
    if not isinstance(limit, int) or limit <= 0:
        limit = 5

    items = _collect_processes_psutil(limit, include_command_line)
    source = "psutil"
    if not items:
        items = _collect_processes_ps(limit, include_command_line)
        source = "ps"

    if items:
        message = f"I found {len(items)} running processes using {source}."
    else:
        message = "I couldn’t collect running processes in this environment."
    return ok(
        {
            "count": len(items),
            "limit": limit,
            "source": source,
            "processes": items,
        },
        message=message,
    )


def register(registry: "CommandRegistry") -> None:
    from pluto.core.registry import CommandRegistry

    if not isinstance(registry, CommandRegistry):  # pragma: no cover - defensive guard
        raise TypeError("registry must be a CommandRegistry")

    registry.command("cpu", cpu)
    registry.command("memory", memory)
    registry.command("disk", disk)
    registry.command("processes", processes, help="List running system processes.")
