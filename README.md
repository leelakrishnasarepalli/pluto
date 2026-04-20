# Pluto

`pluto` is a Typer-based CLI with assistant-style output, system inspection commands, file tools, workflows, and markdown-based memory stores.

https://youtu.be/kiHaWj214pk

[![Plulto CLI Demo](https://github.com/user-attachments/assets/7be14bb6-d962-48f5-953d-2f5ebd21d9dd)](https://www.youtube.com/watch?v=kiHaWj214pk)

## Features

* `pluto cpu` returns CPU usage
* `pluto memory` returns memory usage
* `pluto disk` returns disk usage
* `pluto network wifi status` shows detailed Wi-Fi status (interface, connection state, connected SSID, and signal fields when available)
* `pluto network wifi list` lists nearby Wi-Fi networks and saved/preferred networks
* `pluto network wifi connect <ssid> --password <password>` connects to a Wi-Fi network
* `pluto network wifi disconnect` disconnects from the current Wi-Fi network
* `pluto devices connected` summarizes connected hardware and lists connected Bluetooth device names/labels
* `pluto devices usb` lists USB devices
* `pluto devices bluetooth` lists Bluetooth devices
* `pluto devices bluetooth-connected` lists connected Bluetooth devices
* `pluto stats yesterday` shows active and idle computer time for yesterday
* `pluto stats week` shows the last seven days of computer time
* `pluto insights` shows productivity patterns, app usage, and peak hours
* `pluto storage largest-files` shows the largest files under a path
* `pluto storage breakdown` shows disk and directory usage
* `pluto files search <query>` searches files by name or content
* `pluto files open <path>` opens a file or folder locally
* `pluto apps open "<app>"` opens a macOS app by name
* `pluto apps close "<app>"` closes a macOS app by name
* `pluto screenshot take [--mode full|window|area|clipboard]` captures a screenshot (default: full)
* `pluto screenshot options` shows screenshot capture modes
* `pluto pim calendar-add --title "<title>" --when "<time>"` adds a Calendar event
* `pluto pim calendar-agenda --window today --limit 25` lists upcoming events for today
* `pluto pim reminder-add --title "<title>" --when "<time>"` adds a Reminder
* `pluto pim alarm-set --title "<title>" --when "<time>"` sets an alarm (Reminder-backed)
* `pluto pim note-add --title "<title>" --body "<text>"` adds a Note in Apple Notes
* `pluto pim meeting-guard --lead-minutes 5 --app-name zoom.us` waits and opens an app before the next meeting
* `pluto urls list` lists URL aliases from `data/url.md`
* `pluto urls open --alias <name>` opens an alias URL in Google Chrome
* `pluto urls open --url <https://...>` opens a raw URL in Google Chrome
* `pluto history --limit N` shows the most recent commands
* `pluto replay <id>` re-runs a recorded command
* `pluto prefs show` reads the preferences markdown file
* `pluto prefs add "text"` appends a manual preference
* `pluto prefs analyze` mines `data/memory.md` for patterns and appends insights
* `pluto alias <name> "<target>"` stores a reusable command alias
* `pluto intro` shows Pluto's quick intro and examples as JSON
* `pluto ask "<query>"` plans and runs commands using OpenAI
* `pluto ask --dry-run "<query>"` shows the action plan without execution
* `pluto --confirm ...` enables confirmations for risky operations (default is no prompt)
* `pluto shell` opens an interactive Pluto session
* `pluto repl` is an alias for the interactive shell
* `pluto run <workflow_name>` executes a YAML workflow from `workflows/`
* `pluto workflows list` lists available YAML workflows

Every command execution is logged to `data/memory.md` with:

* `timestamp`
* `command`
* `args`
* `result`
* `duration_ms`
* unique `id`

Preferences are stored in `data/preferences.md` as append-only human-readable markdown with a soul section and learned patterns.
The AI layer uses OpenAI with `gpt-5-mini`, and falls back to a heuristic planner if the API is unavailable.
Plans now include confidence scores for both the overall plan and each action.
Workflows are stored in `workflows/*.yaml` and executed sequentially through the same command dispatcher, so each step is logged automatically.

## Structure

```text
pluto/
├── pyproject.toml
├── requirements.txt
├── data/
│   ├── memory.md
│   ├── aliases.md
│   └── url.md
└── src/
    └── pluto/
        ├── cli.py
        ├── core/
        │   ├── commands.py
        │   ├── errors.py
        │   ├── jsonio.py
        │   ├── models.py
        │   └── registry.py
        ├── files/
        │   └── commands.py
        ├── ai/
        │   ├── agent.py
        │   ├── executor.py
        │   ├── llm.py
        │   └── planner.py
        ├── activity/
        │   ├── analysis.py
        │   ├── commands.py
        │   └── collector.py
        ├── workflows/
        │   ├── commands.py
        │   └── manager.py
        ├── memory/
        │   └── manager.py
        └── system/
            └── commands.py
```

## Run Locally

```bash
cd /Users/pardhuvarma/pluto
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
python -m pluto --help
```

## First Run

```bash
pluto
```

The first time you run Pluto with no command, it shows a large planet diagram and quick-start examples.
Later runs show a compact intro.

If you want the JSON intro on demand:

```bash
pluto intro
```

If you want an interactive shell that stays open:

```bash
pluto shell
```

Inside the shell, type natural language directly (no `ask` prefix needed).  
Examples: `open the calendar app`, `remind me to pay rent tomorrow 9am`, `show connected devices`.

## Configuration

Create a local `.env` file from [`.env.example`](/Users/pardhuvarma/pluto/.env.example) and set your values there. Pluto loads `.env` automatically from the current working directory.

Recommended defaults:

```env
PLUTO_OPENAI_API_KEY=your_key_here
PLUTO_OPENAI_MODEL=gpt-5-mini
PLUTO_OPENAI_TIMEOUT=30

PLUTO_STORAGE_ROOT=~
PLUTO_WELCOME_STATE_PATH=~/.pluto/welcome.json
PLUTO_SHELL_HISTORY_PATH=~/.pluto/shell_history
```

`PLUTO_STORAGE_ROOT` controls the default scan root for `pluto storage largest-files` and `pluto storage breakdown` when `--path` is not provided.
`PLUTO_WELCOME_STATE_PATH` stores the first-run marker that controls the large Pluto landing screen.

You can also install it for normal use:

```bash
pip install .
pluto --help
```

For development-style installs, `pip install -e .` keeps the source tree editable while exposing the `pluto` console script.

## Examples

```bash
pluto cpu
pluto history --limit 5
pluto replay 5aa06f488fee4531bdf5da271ff460e8
pluto ask "check CPU and memory"
pluto ask --dry-run "open preferences"
pluto ask "what is on my calendar today and open zoom 5 minutes before the meeting"
pluto alias fast "cpu"
pluto ask "show connected devices"
pluto ask "what did i do yesterday?"
pluto stats yesterday
pluto stats week
pluto insights
pluto ask "why is my mac slow?"
pluto network wifi status
pluto network wifi list
pluto network wifi diagnose
pluto network wifi connect "My Wi-Fi" --password "secret"
pluto devices bluetooth-connected
pluto devices connected
pluto storage largest-files --limit 10
pluto intro
pluto workflows list
pluto run meeting_concierge
pluto pim calendar-agenda --window today --limit 10
pluto pim meeting-guard --lead-minutes 5 --app-name zoom.us
pluto files search pyproject
pluto files open .
```

## Notes

* Logs are append-only markdown.
* Writes to `data/memory.md` are guarded by a thread lock.
* `data/preferences.md` holds Pluto's soul, notes, and learned usage patterns.
* `pluto files search` uses `rg` when available and falls back to `pathlib`.
* `pluto files open` uses the local opener available on the machine.
* The console entry point is `pluto = pluto.cli:app`.
* PyPI publishing is supported through standard PEP 517/518 packaging metadata in `pyproject.toml`.
* Risky-operation confirmation is disabled by default; pass `--confirm` to enable prompts.
* All configurable values are intended to live in `.env`.
* The first time you run `pluto` with no subcommand, Pluto shows a large planet diagram and a command guide.
* `pluto shell` keeps a session open with history and chat-first natural-language routing.
* Calendar/Zoom automation requires macOS Automation permission for your terminal app (Privacy & Security -> Automation).

## Test And Demo Commands

```bash
# Build sanity
python3 -m compileall src/pluto tests

# Demo preflight (recommended before macOS automation demos)
pluto run demo_preflight
pluto workflows list

# Core system and context
pluto cpu
pluto memory
pluto disk
pluto history --limit 10
pluto ask "what did i do yesterday?"

# File and preference flows
pluto files search demo-codex
pluto files open README.md
pluto prefs show
pluto prefs add "i play cricket"
pluto ask "check my prefs for the sport i play"

# App controls (macOS)
pluto apps open "Notes"
pluto apps close "Notes"
pluto ask "open app Calendar"
pluto ask "close app Calendar"

# Screenshot flows (macOS)
pluto screenshot options
pluto screenshot take
pluto screenshot take --mode window
pluto screenshot take --mode area
pluto screenshot take --mode clipboard
pluto ask "take screenshot"
pluto ask "show screenshot options"

# Calendar / reminder / alarm / notes (macOS)
pluto pim calendar-add --title "Team sync" --when "tomorrow 10am" --duration-min 30
pluto pim calendar-agenda --window today --limit 10
pluto pim reminder-add --title "pay rent" --when "tomorrow 9am"
pluto pim alarm-set --title "Wake up" --when "tomorrow 7am"
pluto pim note-add --title "Pluto demo" --body "Automation commands working"
pluto pim meeting-guard --lead-minutes 5 --app-name zoom.us --max-wait-minutes 60
pluto ask 'remind me to "pay rent" "tomorrow 9am"'
pluto ask 'add to calendar "Team sync" "tomorrow 10am"'
pluto ask 'add note "Demo note" "Pluto can automate Notes app"'
pluto ask "what is on my calendar today and open zoom 5 minutes before the meeting"

# In-depth workflow
pluto run meeting_concierge

# URL aliases and Chrome open (macOS)
pluto urls list
pluto urls open --alias docs
pluto urls open --url https://platform.openai.com/docs
pluto ask "open chrome with alias docs"

# Optional: turn prompts back on for risky commands
pluto --confirm screenshot take --mode full
```
