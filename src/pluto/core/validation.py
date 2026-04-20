from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any

import typer

from pluto.core.errors import ConfirmationRequiredError, ValidationError


@dataclass(slots=True)
class CommandValidator:
    auto: bool = False
    risky_suffixes: tuple[str, ...] = ()
    risky_prefixes: tuple[str, ...] = ("http.", "download.", "upload.", "request.", "fetch.")
    risky_commands: set[str] = field(default_factory=set)

    def register_risky_command(self, command_key: str) -> None:
        self.risky_commands.add(command_key)

    def ensure_registered(self, command_key: str, registered: dict[str, Any]) -> None:
        if command_key not in registered:
            raise ValidationError(f"Command '{command_key}' is not registered.")

    def ensure_safe(self, command_key: str, args: dict[str, Any]) -> None:
        if self.auto or not self.is_risky(command_key, args):
            return
        message = self._confirmation_message(command_key, args)
        if sys.stdin.isatty() and typer.confirm(message, default=False):
            return
        raise ConfirmationRequiredError(
            "Confirmation required for risky operation. Re-run with --auto to skip prompts.",
            {"command": command_key, "args": args},
        )

    def is_risky(self, command_key: str, args: dict[str, Any]) -> bool:
        if command_key in self.risky_commands:
            return True
        if any(command_key.endswith(suffix) for suffix in self.risky_suffixes):
            return True
        if command_key.startswith(self.risky_prefixes):
            return True
        return False

    @staticmethod
    def _confirmation_message(command_key: str, args: dict[str, Any]) -> str:
        parts = [f"Run risky command '{command_key}'?"]
        if args:
            parts.append(f"Args: {args}")
        return " ".join(parts)
