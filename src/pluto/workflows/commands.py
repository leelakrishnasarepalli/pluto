from __future__ import annotations

import typer

from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry


def register(registry: CommandRegistry) -> None:
    registry.group("workflows", help="Workflow discovery commands.")

    def run_workflow(
        workflow_name: str = typer.Argument(..., help="Workflow name to execute."),
    ) -> JSONResponse:
        return registry.workflows.run(workflow_name, registry)

    def list_workflows() -> JSONResponse:
        workflows = registry.workflows.list_workflows()
        return ok(
            {
                "count": len(workflows),
                "workflows": workflows,
                "path": registry.workflows.path,
            },
            message="ok",
        )

    registry.command("run", run_workflow, help="Run a YAML workflow by name.")
    registry.command("list", list_workflows, group="workflows", help="List available workflows.")
