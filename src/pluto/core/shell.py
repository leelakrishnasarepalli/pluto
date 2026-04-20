from __future__ import annotations

import os
import shlex
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click
import typer

from pluto.core.errors import PlutoError
from pluto.core.models import JSONResponse, ok
from pluto.core.welcome import build_intro_payload

try:  # pragma: no cover - readline availability is platform dependent
    import readline
except Exception:  # pragma: no cover - fallback when readline is unavailable
    readline = None  # type: ignore[assignment]


def default_shell_history_path() -> Path:
    override = os.environ.get("PLUTO_SHELL_HISTORY_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".pluto" / "shell_history"


@dataclass(slots=True)
class ShellResult:
    command: str
    args: list[str]
    handled: bool
    succeeded: bool = True
    exited: bool = False


class PlutoShell:
    def __init__(self, registry: "CommandRegistry", *, prompt_name: str = "pluto") -> None:
        from pluto.core.registry import CommandRegistry

        if not isinstance(registry, CommandRegistry):  # pragma: no cover - defensive guard
            raise TypeError("registry must be a CommandRegistry")
        self.registry = registry
        self.prompt_name = prompt_name
        self.history_path = default_shell_history_path()
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self.previous_directory = Path.cwd()
        self.recent_context: deque[str] = deque(maxlen=5)
        self.last_activity: str | None = None
        self._setup_readline()

    def run(self) -> None:
        if sys.stdin.isatty():
            self._print_banner()
            self._interactive_loop()
        else:
            self._stream_stdin()
        self._save_history()

    def _interactive_loop(self) -> None:
        while True:
            try:
                line = input(self._prompt())
            except EOFError:
                break
            for segment in self._split_chain(line):
                result = self._handle_line(segment)
                if result.exited:
                    return
                if not result.succeeded:
                    break

    def _stream_stdin(self) -> None:
        for line in sys.stdin:
            for segment in self._split_chain(line):
                result = self._handle_line(segment)
                if result.exited:
                    return
                if not result.succeeded:
                    break

    def _handle_line(self, raw_line: str) -> ShellResult:
        text = raw_line.strip()
        if not text:
            return ShellResult(command="", args=[], handled=True)
        self._append_history(text)

        built_in = self._handle_builtin(text)
        if built_in is not None:
            self._record_session_activity(built_in)
            return built_in

        if text.startswith("pluto "):
            text = text[6:].strip()
            if not text:
                return ShellResult(command="pluto", args=[], handled=True)

        tokens = self._split(text)
        # Chat-first mode: everything routes through ask unless it's an explicit shell built-in.
        query = text
        if tokens and tokens[0].lower() == "ask":
            query = " ".join(tokens[1:]).strip()
            if not query:
                click.echo("Type your request directly, for example: open calendar and add a reminder for tomorrow 9am.")
                return ShellResult(command="ask", args=[], handled=True, succeeded=False)

        response = self.registry.dispatch("ask", emit=True, log=True, query=query)
        result = ShellResult(command="ask", args=[query], handled=True, succeeded=response.status.value == "ok")
        self._record_session_activity(result)
        return result

    def _handle_builtin(self, text: str) -> ShellResult | None:
        tokens = self._split(text)
        if not tokens:
            return ShellResult(command="", args=[], handled=True)

        command = tokens[0].lower()
        if command in {"exit", "quit"}:
            click.echo("Bye.")
            return ShellResult(command=command, args=tokens[1:], handled=True, succeeded=True, exited=True)
        if command == "help":
            self._print_help()
            return ShellResult(command=command, args=tokens[1:], handled=True)
        if command == "clear":
            click.clear()
            return ShellResult(command=command, args=tokens[1:], handled=True)
        if command == "pwd":
            click.echo(str(Path.cwd()))
            return ShellResult(command=command, args=tokens[1:], handled=True)
        if command == "cd":
            succeeded = self._change_directory(tokens[1:] if len(tokens) > 1 else [])
            return ShellResult(command=command, args=tokens[1:], handled=True, succeeded=succeeded)
        return None

    def _handle_alias(self, text: str) -> ShellResult | None:
        tokens = self._split(text)
        if not tokens:
            return None
        alias = self.registry.aliases.resolve(tokens[0])
        if alias is None:
            return None
        command = alias.get("command")
        args = alias.get("args", {})
        if not isinstance(command, str) or not command.strip():
            return None
        if not isinstance(args, dict):
            args = {}

        if args:
            try:
                response = self.registry.dispatch(command, emit=True, log=True, **args)
                return ShellResult(command=command, args=tokens[1:], handled=True, succeeded=response.status.value == "ok")
            except PlutoError:
                return ShellResult(command=command, args=tokens[1:], handled=True, succeeded=False)

        alias_tokens = self._command_key_to_tokens(command)
        if alias_tokens is None:
            return None
        combined = alias_tokens + tokens[1:]
        succeeded = self._invoke_cli(combined)
        return ShellResult(command=command, args=tokens[1:], handled=True, succeeded=succeeded)

    def _invoke_cli(self, args: list[str]) -> bool:
        try:
            self.registry.app(prog_name=self.prompt_name, args=args, standalone_mode=False)
            return True
        except typer.Exit:
            return False
        except click.ClickException as exc:
            click.echo(exc.format_message())
            return False
        except SystemExit as exc:
            return getattr(exc, "code", 1) in (0, None)
        except PlutoError:
            return False
        except Exception:
            return False

    def _resolve_command_tokens(self, tokens: list[str]) -> list[str] | None:
        for length in range(len(tokens), 0, -1):
            candidate = ".".join(tokens[:length])
            if candidate in self.registry.handlers:
                return tokens[:length]
        return None

    def _looks_like_partial_group(self, tokens: list[str]) -> bool:
        for length in range(1, len(tokens) + 1):
            candidate = ".".join(tokens[:length])
            if candidate in self.registry.groups:
                return True
        return False

    def _change_directory(self, args: list[str]) -> bool:
        target = args[0] if args else str(Path.home())
        if target == "-":
            target_path = self.previous_directory
        else:
            target_path = Path(target).expanduser()
        if not target_path.exists():
            click.echo(f"No such directory: {target_path}")
            return False
        if not target_path.is_dir():
            click.echo(f"Not a directory: {target_path}")
            return False
        self.previous_directory = Path.cwd()
        os.chdir(target_path)
        click.echo(str(Path.cwd()))
        return True

    def _prompt(self) -> str:
        cwd = str(Path.cwd()).replace(str(Path.home()), "~")
        prompt = click.style(self.prompt_name, fg="magenta", bold=True)
        location = click.style(cwd, fg="cyan")
        status = click.style(f"[{self.last_activity}]", fg="green") if self.last_activity else ""
        spacer = " " if status else ""
        return f"{prompt} {location}{spacer}{status} > "

    def _print_banner(self) -> None:
        payload = build_intro_payload(first_run=False)
        click.echo(payload["diagram"])
        click.echo("Interactive shell: type natural language requests directly.")
        click.echo("Examples: open calendar, remind me to pay rent tomorrow 9am, show nearby wifi networks.")

    def _print_help(self) -> None:
        click.echo("Built-ins: help, clear, cd, pwd, exit, quit")
        click.echo("Chat mode: type natural requests directly; Pluto routes them with ask.")
        click.echo("You do not need to prefix with 'ask'.")

    def _append_history(self, line: str) -> None:
        if readline is None:
            return
        try:
            readline.add_history(line)
        except Exception:
            pass

    def _setup_readline(self) -> None:
        if readline is None:
            return
        try:
            if self.history_path.exists():
                readline.read_history_file(self.history_path)
        except Exception:
            pass
        try:
            readline.set_completer(self._complete)
            readline.parse_and_bind("tab: complete")
        except Exception:
            pass

    def _save_history(self) -> None:
        if readline is None:
            return
        try:
            readline.write_history_file(self.history_path)
        except Exception:
            pass

    def _complete(self, text: str, state: int) -> str | None:
        options = self._completion_candidates()
        matches = [item for item in options if item.startswith(text)]
        if state < len(matches):
            return matches[state]
        return None

    def _completion_candidates(self) -> list[str]:
        candidates = sorted(
            {
                "help",
                "clear",
                "cd",
                "pwd",
                "exit",
                "quit",
                "ask",
            }
        )
        return candidates

    @staticmethod
    def _split(text: str) -> list[str]:
        try:
            return shlex.split(text)
        except ValueError:
            return text.split()

    def _command_key_to_tokens(self, command_key: str) -> list[str] | None:
        if not command_key:
            return None
        if command_key in self.registry.handlers:
            return command_key.split(".")
        return None

    @staticmethod
    def _split_chain(line: str) -> list[str]:
        segments: list[str] = []
        current: list[str] = []
        single = False
        double = False
        index = 0
        while index < len(line):
            char = line[index]
            if char == "'" and not double:
                single = not single
                current.append(char)
            elif char == '"' and not single:
                double = not double
                current.append(char)
            elif char == "&" and not single and not double and index + 1 < len(line) and line[index + 1] == "&":
                segment = "".join(current).strip()
                if segment:
                    segments.append(segment)
                current = []
                index += 1
            else:
                current.append(char)
            index += 1
        segment = "".join(current).strip()
        if segment:
            segments.append(segment)
        return segments or [line.strip()]

    def _record_session_activity(self, result: ShellResult) -> None:
        if not result.handled:
            return
        if result.command:
            note = result.command.replace(".", " ")
            if result.succeeded:
                self.last_activity = f"{note} ok"
            else:
                self.last_activity = f"{note} issue"
            self.recent_context.appendleft(self.last_activity)
