from __future__ import annotations

import logging

import typer

from pluto.core.env import load_environment
from pluto.core.commands import register as register_core_commands
from pluto.core.jsonio import configure_logging
from pluto.core.registry import CommandRegistry
from pluto.core.welcome import WelcomeStateManager, build_welcome_screen
from pluto.activity.commands import register as register_activity_commands
from pluto.ai.agent import register as register_ai_commands
from pluto.files.commands import register as register_file_commands
from pluto.devices.commands import register as register_device_commands
from pluto.network.commands import register as register_network_commands
from pluto.preferences.commands import register as register_preferences_commands
from pluto.apps.commands import register as register_apps_commands
from pluto.screenshot.commands import register as register_screenshot_commands
from pluto.pim.commands import register as register_pim_commands
from pluto.urls.commands import register as register_url_commands
from pluto.system.commands import register as register_system_commands
from pluto.storage.commands import register as register_storage_commands
from pluto.workflows.commands import register as register_workflow_commands

REGISTRY = CommandRegistry()
ENV_PATH = load_environment()
WELCOME = WelcomeStateManager()


def build_app() -> typer.Typer:
    register_core_commands(REGISTRY)
    register_activity_commands(REGISTRY)
    register_ai_commands(REGISTRY)
    register_system_commands(REGISTRY)
    register_file_commands(REGISTRY)
    register_network_commands(REGISTRY)
    register_device_commands(REGISTRY)
    register_storage_commands(REGISTRY)
    register_preferences_commands(REGISTRY)
    register_apps_commands(REGISTRY)
    register_screenshot_commands(REGISTRY)
    register_pim_commands(REGISTRY)
    register_url_commands(REGISTRY)
    register_workflow_commands(REGISTRY)
    return REGISTRY.app


app = build_app()


@app.callback(invoke_without_command=True)
def main_callback(
    ctx: typer.Context,
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable debug logging."),
    auto: bool = typer.Option(
        True,
        "--auto/--confirm",
        help="Skip confirmation prompts for risky operations (default: enabled).",
    ),
) -> None:
    configure_logging("DEBUG" if verbose else "INFO")
    REGISTRY.validator.auto = auto
    logging.getLogger(__name__).debug("Pluto initialized")
    if ctx.invoked_subcommand is None:
        first_run = WELCOME.consume_first_run()
        typer.echo(build_welcome_screen(help_text=ctx.command.get_help(ctx), first_run=first_run))
        raise typer.Exit(code=0)


def main() -> None:
    app()
