from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from pluto.core.errors import NotFoundError, ValidationError, WorkflowError
from pluto.core.models import JSONResponse, error, ok

if TYPE_CHECKING:
    from pluto.core.registry import CommandRegistry


def default_workflows_path() -> Path:
    override = os.environ.get("PLUTO_WORKFLOWS_PATH")
    if override:
        return Path(override).expanduser()
    return Path.cwd() / "workflows"


@dataclass(slots=True)
class WorkflowStep:
    command: str
    args: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "args": self.args}


@dataclass(slots=True)
class WorkflowDefinition:
    name: str
    steps: list[WorkflowStep]
    description: str | None = None
    path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "steps": [step.to_dict() for step in self.steps],
        }


@dataclass(slots=True)
class WorkflowStepResult:
    command: str
    args: dict[str, Any]
    status: str
    result: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "args": self.args,
            "status": self.status,
            "result": self.result,
        }


class WorkflowManager:
    def __init__(self, path: Path | None = None) -> None:
        self.path = (path or default_workflows_path()).expanduser()
        self.path.mkdir(parents=True, exist_ok=True)

    def list_workflows(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for workflow_path in sorted(self.path.glob("*.yaml")) + sorted(self.path.glob("*.yml")):
            try:
                workflow = self.load_workflow(workflow_path.stem)
            except WorkflowError:
                continue
            items.append(
                {
                    "name": workflow.name,
                    "description": workflow.description,
                    "path": workflow.path,
                    "step_count": len(workflow.steps),
                }
            )
        return items

    def load_workflow(self, name: str) -> WorkflowDefinition:
        workflow_path = self._find_workflow_file(name)
        try:
            payload = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:  # pragma: no cover - parsing dependent
            raise WorkflowError(f"Workflow '{name}' contains invalid YAML.") from exc

        if not isinstance(payload, dict):
            raise WorkflowError(f"Workflow '{name}' must be a YAML mapping.")

        declared_name = payload.get("name")
        if not isinstance(declared_name, str) or not declared_name.strip():
            declared_name = workflow_path.stem
        steps_data = payload.get("steps")
        if not isinstance(steps_data, list) or not steps_data:
            raise WorkflowError(f"Workflow '{name}' must define a non-empty steps list.")

        steps: list[WorkflowStep] = []
        for index, step_data in enumerate(steps_data):
            if not isinstance(step_data, dict):
                raise WorkflowError(f"Workflow '{name}' step {index} must be a mapping.")
            command = step_data.get("command")
            args = step_data.get("args", {})
            if not isinstance(command, str) or not command.strip():
                raise WorkflowError(f"Workflow '{name}' step {index} is missing a command.")
            if not isinstance(args, dict):
                raise WorkflowError(f"Workflow '{name}' step {index} args must be a mapping.")
            steps.append(WorkflowStep(command=command.strip(), args=args))

        description = payload.get("description")
        if description is not None and not isinstance(description, str):
            description = None

        return WorkflowDefinition(
            name=declared_name.strip(),
            steps=steps,
            description=description,
            path=workflow_path,
        )

    def run(self, name: str, registry: "CommandRegistry") -> JSONResponse:
        workflow = self.load_workflow(name)
        step_results: list[WorkflowStepResult] = []

        for step in workflow.steps:
            if step.command not in registry.handlers:
                raise ValidationError(f"Workflow '{workflow.name}' uses unknown command '{step.command}'.")
            response = registry.dispatch(step.command, emit=False, log=True, **step.args)
            result = response.to_dict()
            step_result = WorkflowStepResult(
                command=step.command,
                args=step.args,
                status=result.get("status", "error"),
                result=result,
            )
            step_results.append(step_result)
            if step_result.status != "ok":
                return error(
                    f"Workflow '{workflow.name}' stopped at step '{step.command}'.",
                    {
                        "workflow": workflow.to_dict(),
                        "steps": [item.to_dict() for item in step_results],
                    },
                )

        return ok(
            {
                "workflow": workflow.to_dict(),
                "steps": [item.to_dict() for item in step_results],
            },
            message=f"Workflow '{workflow.name}' completed.",
        )

    def _find_workflow_file(self, name: str) -> Path:
        for suffix in (".yaml", ".yml"):
            candidate = self.path / f"{name}{suffix}"
            if candidate.exists():
                return candidate
        for workflow_path in sorted(self.path.glob("*.yaml")) + sorted(self.path.glob("*.yml")):
            try:
                payload = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
            except yaml.YAMLError:
                continue
            if isinstance(payload, dict):
                declared_name = payload.get("name")
                if isinstance(declared_name, str) and declared_name.strip() == name:
                    return workflow_path
        raise NotFoundError(f"Workflow '{name}' was not found.")
