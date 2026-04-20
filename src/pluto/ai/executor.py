from __future__ import annotations

import inspect
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from pluto.ai.planner import ActionPlan
from pluto.core.errors import ValidationError
from pluto.core.registry import CommandRegistry


@dataclass(slots=True)
class StepResult:
    command: str
    args: dict[str, Any]
    status: str
    duration_ms: float
    result: dict[str, Any] | None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "command": self.command,
            "args": self.args,
            "status": self.status,
            "duration_ms": self.duration_ms,
            "result": self.result,
            "data": self.result.get("data") if isinstance(self.result, dict) else None,
        }
        if self.error is not None:
            payload["error"] = self.error
        return payload


class Executor:
    def __init__(self, registry: CommandRegistry) -> None:
        self.registry = registry

    def execute(self, plan: ActionPlan) -> list[StepResult]:
        results: list[StepResult] = []
        for action in plan.actions:
            self._validate_action(action.command, action.args)
            started_at = perf_counter()
            response = self.registry.dispatch(action.command, emit=False, log=True, **action.args)
            duration_ms = round((perf_counter() - started_at) * 1000, 3)
            result_dict = response.to_dict()
            status = result_dict.get("status", "error")
            error_message = None
            if status != "ok":
                error_message = result_dict.get("message")
            results.append(
                StepResult(
                    command=action.command,
                    args=action.args,
                    status=str(status),
                    duration_ms=duration_ms,
                    result=result_dict,
                    error=error_message if isinstance(error_message, str) else None,
                )
            )
        return results

    def _validate_action(self, command: str, args: dict[str, Any]) -> None:
        if command not in self.registry.handlers:
            raise ValidationError(f"Command '{command}' is not registered and cannot be executed.")
        if not isinstance(args, dict):
            raise ValidationError(f"Arguments for command '{command}' must be an object.")

        signature = inspect.signature(self.registry.handlers[command])
        try:
            signature.bind(**args)
        except TypeError as exc:
            raise ValidationError(f"Invalid arguments for command '{command}': {exc}") from exc
