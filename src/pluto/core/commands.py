from __future__ import annotations

import typer

from pluto.core.errors import NotFoundError, ValidationError
from pluto.core.jsonio import build_metadata
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry
from pluto.core.shell import PlutoShell
from pluto.core.welcome import build_intro_payload


def version() -> JSONResponse:
    return ok(
        {
            "name": "pluto",
            "version": build_metadata()["version"],
        },
        message="I checked the Pluto version.",
    )


def register(registry: CommandRegistry) -> None:
    registry.command("version", version, help="Show Pluto version information.")

    def history_command(
        limit: int = typer.Option(10, "--limit", min=1, help="Number of commands to show."),
        since_hours: int | None = typer.Option(
            None,
            "--since-hours",
            min=1,
            help="Only include commands from the last N hours.",
        ),
    ) -> JSONResponse:
        if not isinstance(limit, int) or limit <= 0:
            limit = 10
        if not isinstance(since_hours, int) or since_hours <= 0:
            since_hours = None
        entries = registry.memory.read_since(since_hours, limit) if since_hours is not None else registry.memory.read_recent(limit)
        return ok(
            {
                "limit": limit,
                "since_hours": since_hours,
                "count": len(entries),
                "entries": entries,
            },
            message=(
                f"I pulled up {len(entries)} recent commands."
                if entries
                else "I couldn’t find any recent commands."
            ),
        )

    def replay_command(
        command_id: str = typer.Argument(..., help="Command ID to re-run."),
    ) -> JSONResponse:
        entry = registry.memory.get(command_id)
        if entry is None:
            raise NotFoundError(f"Command id '{command_id}' was not found.")

        command_key = entry.get("command")
        if not isinstance(command_key, str) or command_key not in registry.handlers:
            raise ValidationError(f"Command '{command_key}' is not available for replay.")
        if command_key == "replay":
            raise ValidationError("Replay entries cannot be replayed. Use the original command id.")

        args = entry.get("args", {})
        if not isinstance(args, dict):
            raise ValidationError(f"Replay data for command '{command_id}' is invalid.")

        return registry.dispatch(command_key, emit=False, log=True, **args)

    registry.command("history", history_command, help="Show recent command history.")
    registry.command("replay", replay_command, help="Re-run a command from history by id.")

    def alias_command(
        name: str = typer.Argument(..., help="Alias name to create."),
        target: str = typer.Argument(..., help="Registered command or workflow target."),
    ) -> JSONResponse:
        alias = registry.aliases.register(
            name,
            target,
            registered_commands=registry.handlers,
            available_workflows=[item["name"] for item in registry.workflows.list_workflows()],
        )
        return ok(
            {
                "alias": alias.to_dict(),
                "path": registry.aliases.path,
            },
            message=f"Alias '{alias.name}' stored.",
        )

    registry.command("alias", alias_command, help="Create a reusable alias for a command or workflow.")

    def intro_command() -> JSONResponse:
        return ok(
            build_intro_payload(first_run=False),
            message="ok",
        )

    registry.command("intro", intro_command, help="Show Pluto's quick intro.")

    def shell_command() -> JSONResponse:
        shell = PlutoShell(registry)
        shell.run()
        return ok(
            {
                "mode": "interactive",
                "history_path": shell.history_path,
            },
            message="I closed the Pluto shell.",
        )

    registry.command("shell", shell_command, help="Open Pluto's interactive shell.")
    registry.command("repl", shell_command, help="Open Pluto's interactive shell.")
