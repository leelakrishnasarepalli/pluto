from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from functools import wraps
from time import perf_counter
from typing import Any, Callable
from uuid import uuid4

import typer
from typer.models import ArgumentInfo, OptionInfo

from pluto.core.jsonio import emit as emit_json
from pluto.core.jsonio import run_command
from pluto.core.memory_summary import build_memory_snapshot
from pluto.core.models import JSONResponse, Status, error
from pluto.core.errors import PlutoError
from pluto.core.aliases import AliasManager
from pluto.core.validation import CommandValidator
from pluto.memory.manager import MemoryEntry, MemoryManager
from pluto.workflows.manager import WorkflowManager


@dataclass(slots=True)
class CommandRegistry:
    """Register commands and groups against a Typer app."""

    memory: MemoryManager = field(default_factory=MemoryManager)
    aliases: AliasManager = field(default_factory=AliasManager)
    workflows: WorkflowManager = field(default_factory=WorkflowManager)
    validator: CommandValidator = field(default_factory=CommandValidator)
    app: typer.Typer = field(
        default_factory=lambda: typer.Typer(
            help=None,
            add_completion=False,
            no_args_is_help=False,
        )
    )
    groups: dict[str, typer.Typer] = field(default_factory=dict)
    commands: list[str] = field(default_factory=list)
    handlers: dict[str, Callable[..., Any]] = field(default_factory=dict)

    def group(self, name: str, *, help: str | None = None) -> typer.Typer:
        parts = [part for part in name.split(".") if part]
        if not parts:
            raise ValueError("Group name cannot be empty.")

        parent = self.app
        path_parts: list[str] = []
        group_app: typer.Typer | None = None
        for index, part in enumerate(parts):
            path_parts.append(part)
            group_key = ".".join(path_parts)
            group_app = self.groups.get(group_key)
            if group_app is None:
                group_app = typer.Typer(help=help if index == len(parts) - 1 else None, no_args_is_help=True)
                parent.add_typer(group_app, name=part)
                self.groups[group_key] = group_app
            parent = group_app

        if group_app is None:  # pragma: no cover - defensive guard
            raise ValueError(f"Group '{name}' could not be created.")
        return group_app

    def command(
        self,
        name: str,
        func: Callable[..., Any],
        *,
        group: str | None = None,
        help: str | None = None,
    ) -> None:
        command_key = name if group is None else f"{group}.{name}"
        if command_key in self.commands:
            raise ValueError(f"Command '{name}' is already registered.")

        if command_key in {
            "network.wifi.connect",
            "network.wifi.disconnect",
            "apps.open",
            "apps.close",
            "screenshot.take",
            "pim.calendar-add",
            "pim.reminder-add",
            "pim.alarm-set",
            "pim.note-add",
            "pim.meeting-guard",
            "urls.open",
        }:
            self.validator.register_risky_command(command_key)

        self.handlers[command_key] = func
        target = self.app if group is None else self.group(group)

        @wraps(func)
        def runner(*args: Any, **kwargs: Any) -> None:
            self.dispatch(command_key, *args, emit=True, log=True, **kwargs)

        target.command(name, help=help)(runner)
        self.commands.append(command_key)

    def dispatch(
        self,
        command_key: str,
        *args: Any,
        emit: bool = True,
        log: bool = True,
        **kwargs: Any,
    ) -> JSONResponse:
        try:
            self.validator.ensure_registered(command_key, self.handlers)
            func = self.handlers[command_key]
            call_kwargs = self._coerce_typer_defaults(func, kwargs if isinstance(kwargs, dict) else {})
            self.validator.ensure_safe(command_key, call_kwargs)
            command_id = uuid4().hex
            started_at = perf_counter()
            response = run_command(func, *args, **call_kwargs)
            duration_ms = round((perf_counter() - started_at) * 1000, 3)
            memory_snapshot = build_memory_snapshot(command_key, response.to_dict())
            entry = MemoryEntry(
                id=command_id,
                timestamp=self.memory.timestamp(),
                command=command_key,
                args=self._serialize_args(func, *args, **call_kwargs),
                summary=memory_snapshot["summary"],
                result=memory_snapshot["result"],
                duration_ms=duration_ms,
                highlights=memory_snapshot["highlights"],
                issues=memory_snapshot["issues"],
            )
            if log:
                self.memory.append(entry)
        except PlutoError as exc:
            response = error("Pluto ran into issues, try again.")
            self._log_command_failure(command_key, exc)
            if emit:
                emit_json(response)
                raise typer.Exit(code=exc.exit_code) from exc
            return response

        if emit:
            emit_json(response)
            if response.status == Status.ERROR:
                raise typer.Exit(code=1)
        return response

    @staticmethod
    def _log_command_failure(command_key: str, exc: PlutoError) -> None:
        import logging

        logging.getLogger(__name__).warning("Command '%s' failed: %s", command_key, exc.message)

    def _serialize_args(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        signature = inspect.signature(func)
        bound = signature.bind_partial(*args, **kwargs)
        bound.apply_defaults()
        return {name: self._serialize_value(value) for name, value in bound.arguments.items()}

    @staticmethod
    def _coerce_typer_defaults(func: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
        signature = inspect.signature(func)
        normalized = dict(kwargs)

        for name, value in list(normalized.items()):
            normalized[name] = CommandRegistry._resolve_typer_value(value)

        for name, parameter in signature.parameters.items():
            if name in normalized:
                continue
            default = parameter.default
            resolved_default = CommandRegistry._resolve_typer_value(default)
            if resolved_default is _MISSING:
                continue
            normalized[name] = resolved_default
        return normalized

    @staticmethod
    def _serialize_value(value: Any) -> Any:
        from pluto.core.models import _serialize

        return _serialize(value)

    @staticmethod
    def _resolve_typer_value(value: Any) -> Any:
        if isinstance(value, (OptionInfo, ArgumentInfo)):
            inner = value.default
            if inner is ...:
                return _MISSING
            return inner
        return value


_MISSING = object()
