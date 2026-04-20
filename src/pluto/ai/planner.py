from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pluto.ai.llm import LLMError, LLMProvider


_ASSISTANT_STYLE_GUIDE = (
    "Be proactive, action-oriented, supportive, and knowledgeable. "
    "Speak in a warm, conversational way like a trusted partner who already understands the user's goal. "
    "Lead with the answer, clearly state what was done, and include the most useful next step when relevant. "
    "Keep every response to two short sentences unless a compact result list is necessary. "
    "Use calm, confident language. Avoid hedging, filler, and overly formal wording."
)


@dataclass(slots=True)
class Action:
    command: str
    args: dict[str, Any]
    confidence: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "args": self.args, "confidence": self.confidence}


@dataclass(slots=True)
class ActionPlan:
    actions: list[Action]
    source: str
    rationale: str
    confidence: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return {
            "actions": [action.to_dict() for action in self.actions],
            "source": self.source,
            "rationale": self.rationale,
            "confidence": self.confidence,
        }


@dataclass(slots=True)
class AgentContext:
    recent_memory: list[dict[str, Any]]
    recent_usage: dict[str, Any]
    preferences: str
    available_commands: list[str]
    available_workflows: list[str]
    available_aliases: list[dict[str, Any]]


class Planner:
    def __init__(self, llm: LLMProvider) -> None:
        self.llm = llm

    def plan(self, query: str, context: AgentContext) -> ActionPlan:
        messages = [
            {
                "role": "system",
                "content": (
                    "You turn user requests into a JSON action plan for Pluto. "
                    "Return only JSON with an actions array. "
                    'Format: {"actions":[{"command":"cpu","args":{}}]}. '
                    "Use only these registered commands: "
                    + ", ".join(context.available_commands)
                    + ". Do not invent shell commands, subprocess calls, or direct system calls. "
                    "Respect stored aliases and workflows when they match the intent. "
                    + _ASSISTANT_STYLE_GUIDE
                ),
            },
            {
                "role": "user",
                "content": self._build_user_prompt(query, context),
            },
        ]

        try:
            raw = self.llm.complete(messages, response_format="json")
            plan = self._parse_plan(raw, source=getattr(self.llm, "name", "llm"))
            plan.actions = self._normalize_actions_for_query(query, plan.actions)
            available = set(context.available_commands)
            plan.actions = [action for action in plan.actions if action.command in available]
            if not plan.actions:
                return self._heuristic_plan(query, context)
            return plan
        except Exception:
            return self._heuristic_plan(query, context)

    def summarize(self, query: str, plan: ActionPlan, executed_steps: list[dict[str, Any]], context: AgentContext) -> str:
        meeting_summary = _meeting_flow_summary(executed_steps)
        if meeting_summary is not None:
            return meeting_summary

        messages = [
            {
                "role": "system",
                "content": (
                    "Write a concise, human-readable answer based on the executed Pluto steps. "
                    "Sound proactive, action-oriented, supportive, and knowledgeable. "
                "Speak in a warm, conversational way like a trusted partner. "
                "Keep the answer to two short sentences, mention what was run, summarize the outcome, and add the most useful next step when relevant. "
                "Never use phrases like 'I can keep going', 'I can keep refining', or similar filler. "
                "When the command is one that can be repeated over time, compare the latest result against recent_memory and the preferences context. "
                "If recent_usage shows the same command has been run often in the last 24 hours, mention that briefly. "
                "If the result looks unchanged or has been checked often, say so briefly in a natural way."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "query": query,
                        "plan": plan.to_dict(),
                        "executed_steps": executed_steps,
                        "recent_memory": context.recent_memory[-5:],
                        "recent_usage": context.recent_usage,
                        "preferences_excerpt": context.preferences[-1200:],
                    },
                    indent=2,
                    default=str,
                ),
            },
        ]
        try:
            summary = self.llm.complete(messages, response_format="text")
            return _strip_keep_going_filler(summary)
        except Exception:
            return self._fallback_summary(plan, executed_steps)

    def _parse_plan(self, raw: str, *, source: str) -> ActionPlan:
        payload = self._extract_json(raw)
        actions = self._validate_plan_payload(payload)

        rationale = payload.get("rationale")
        if not isinstance(rationale, str):
            rationale = "LLM-generated plan."
        confidence = _normalize_confidence(payload.get("confidence"), default=0.8)
        return ActionPlan(actions=actions, source=source, rationale=rationale, confidence=confidence)

    def _heuristic_plan(self, query: str, context: AgentContext) -> ActionPlan:
        lowered = query.lower()
        actions: list[Action] = []
        seen_commands: set[str] = set()

        file_path = _extract_path_candidate(query)
        search_term = _extract_search_term(query)
        alias_actions = _match_aliases(query, context.available_aliases)
        for action in alias_actions:
            _append_action(actions, seen_commands, action)

        if _is_command_usage_question(lowered) and "prefs.analyze" in context.available_commands:
            _append_action(
                actions,
                seen_commands,
                Action(command="prefs.analyze", args={"question": query}, confidence=0.94),
            )

        if any(term in lowered for term in ("slow", "sluggish", "lag", "lagging", "why is my mac slow", "mac slow")):
            _append_action(actions, seen_commands, Action(command="cpu", args={}, confidence=0.96))
            _append_action(actions, seen_commands, Action(command="memory", args={}, confidence=0.94))
            _append_action(actions, seen_commands, Action(command="disk", args={}, confidence=0.91))
            _append_action(actions, seen_commands, Action(command="history", args={"limit": 10}, confidence=0.76))
        elif "cpu" in lowered or "processor" in lowered:
            _append_action(actions, seen_commands, Action(command="cpu", args={}, confidence=0.95))
        if "memory" in lowered and "preferences" not in lowered:
            _append_action(actions, seen_commands, Action(command="memory", args={}, confidence=0.93))
        if ("disk" in lowered or "storage" in lowered) and not _is_storage_breakdown_intent(lowered):
            _append_action(actions, seen_commands, Action(command="disk", args={}, confidence=0.9))
        if "history" in lowered or "recent commands" in lowered or "last commands" in lowered:
            _append_action(actions, seen_commands, Action(command="history", args={"limit": 10}, confidence=0.9))
        if any(term in lowered for term in ("preference", "preferences", "prefs")):
            if _is_preferences_question_intent(lowered):
                _append_action(
                    actions,
                    seen_commands,
                    Action(command="prefs.analyze", args={"question": query}, confidence=0.93),
                )
            elif _is_preferences_recall_intent(lowered):
                _append_action(actions, seen_commands, Action(command="prefs.show", args={"summary": True}, confidence=0.92))
            elif "show" in lowered or "display" in lowered or "view" in lowered:
                _append_action(actions, seen_commands, Action(command="prefs.show", args={}, confidence=0.9))
            elif "open" in lowered or "launch" in lowered:
                open_path = _extract_path_candidate(query)
                open_args: dict[str, Any] = {}
                if open_path is not None:
                    open_args["path"] = open_path
                else:
                    open_args["query"] = query
                _append_action(
                    actions,
                    seen_commands,
                    Action(
                        command="files.open",
                        args=open_args,
                        confidence=0.84,
                    ),
                )
            elif "add" in lowered or "append" in lowered or "remember" in lowered:
                text = _extract_quoted_text(query) or query
                _append_action(actions, seen_commands, Action(command="prefs.add", args={"text": text}, confidence=0.86))
            else:
                _append_action(actions, seen_commands, Action(command="prefs.analyze", args={}, confidence=0.88))
        elif any(term in lowered for term in ("what i like", "what do i like", "what i prefer", "my likes")) and "prefs.show" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="prefs.show", args={"summary": True}, confidence=0.9))
        if ("search" in lowered or "find" in lowered or "look up" in lowered) and "files.search" in context.available_commands:
            search_args: dict[str, Any] = {
                "query": search_term or query,
                "limit": _extract_limit(query, default=5),
                "root": _infer_search_root(query),
            }
            kind = _infer_search_kind(query)
            if kind is not None:
                search_args["kind"] = kind
            _append_action(
                actions,
                seen_commands,
                Action(
                    command="files.search",
                    args={key: value for key, value in search_args.items() if value is not None},
                    confidence=0.8,
                ),
            )
        if (
            ("open" in lowered or "launch" in lowered)
            and not _is_non_file_open_request(lowered)
            and "files.open" in context.available_commands
            and file_path
        ):
            _append_action(actions, seen_commands, Action(command="files.open", args={"path": file_path}, confidence=0.78))
        elif (
            ("open" in lowered or "launch" in lowered)
            and not _is_non_file_open_request(lowered)
            and "files.open" in context.available_commands
        ):
            _append_action(actions, seen_commands, Action(command="files.open", args={"query": query}, confidence=0.74))
        workflow_name = _match_workflow_name(query, context.available_workflows)
        if workflow_name and ("run" in lowered or "execute" in lowered or "workflow" in lowered or "workflows" in lowered):
            _append_action(actions, seen_commands, Action(command="run", args={"workflow_name": workflow_name}, confidence=0.91))

        if any(term in lowered for term in ("url list", "list urls", "list url aliases", "show urls", "show url aliases")) and "urls.list" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="urls.list", args={}, confidence=0.92))
        if (
            any(term in lowered for term in ("chrome", "browser"))
            and any(term in lowered for term in ("open", "url", "website", "site", "alias"))
            and "urls.open" in context.available_commands
        ):
            url_target = _extract_url(query)
            alias_target = _extract_url_alias(query)
            if isinstance(url_target, str) and url_target.strip():
                _append_action(actions, seen_commands, Action(command="urls.open", args={"url": url_target.strip()}, confidence=0.9))
            elif isinstance(alias_target, str) and alias_target.strip():
                _append_action(actions, seen_commands, Action(command="urls.open", args={"alias": alias_target.strip()}, confidence=0.88))

        if any(term in lowered for term in ("screenshot options", "screenshot modes", "available screenshot options")) and "screenshot.options" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="screenshot.options", args={}, confidence=0.93))
        if (
            any(term in lowered for term in ("screenshot", "screen shot", "capture screen", "take screenshot"))
            and not any(term in lowered for term in ("screenshot options", "screenshot modes", "available screenshot options"))
            and "screenshot.take" in context.available_commands
        ):
            screenshot_mode = _infer_screenshot_mode(query)
            args = {"mode": screenshot_mode} if screenshot_mode else {}
            _append_action(actions, seen_commands, Action(command="screenshot.take", args=args, confidence=0.89))

        if _is_app_close_intent(query) and "apps.close" in context.available_commands:
            app_name = _extract_app_name(query, action="close")
            if app_name:
                _append_action(actions, seen_commands, Action(command="apps.close", args={"app_name": app_name}, confidence=0.9))
        if (
            not any(action.command == "urls.open" for action in actions)
            and not any(action.command == "urls.list" for action in actions)
            and _is_app_open_intent(query)
            and "apps.open" in context.available_commands
        ):
            app_name = _extract_app_name(query, action="open")
            if app_name:
                _append_action(actions, seen_commands, Action(command="apps.open", args={"app_name": app_name}, confidence=0.89))

        if _is_calendar_add_intent(lowered) and "pim.calendar-add" in context.available_commands:
            title, when_text = _extract_title_and_when(query, mode="calendar")
            if title and when_text:
                _append_action(
                    actions,
                    seen_commands,
                    Action(command="pim.calendar-add", args={"title": title, "when": when_text}, confidence=0.86),
                )
        if _is_reminder_add_intent(lowered) and "pim.reminder-add" in context.available_commands:
            title, when_text = _extract_title_and_when(query, mode="reminder")
            if title and when_text:
                _append_action(
                    actions,
                    seen_commands,
                    Action(command="pim.reminder-add", args={"title": title, "when": when_text}, confidence=0.87),
                )
        if _is_alarm_set_intent(lowered) and "pim.alarm-set" in context.available_commands:
            title, when_text = _extract_title_and_when(query, mode="alarm")
            if when_text:
                args: dict[str, Any] = {"when": when_text}
                if title:
                    args["title"] = title
                _append_action(actions, seen_commands, Action(command="pim.alarm-set", args=args, confidence=0.85))
        if _is_note_add_intent(lowered) and "pim.note-add" in context.available_commands:
            title, body = _extract_note_payload(query)
            if title and body:
                _append_action(
                    actions,
                    seen_commands,
                    Action(command="pim.note-add", args={"title": title, "body": body}, confidence=0.85),
                )
        if _is_calendar_agenda_intent(lowered) and "pim.calendar-agenda" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="pim.calendar-agenda", args={"window": "today"}, confidence=0.93))
        if _is_meeting_guard_intent(lowered) and "pim.meeting-guard" in context.available_commands:
            _append_action(
                actions,
                seen_commands,
                Action(
                    command="pim.meeting-guard",
                    args={"lead_minutes": _extract_lead_minutes(query, default=5), "app_name": "zoom.us"},
                    confidence=0.9,
                ),
            )

        if "files" in lowered and not any(action.command.startswith("files.") for action in actions):
            if "search" in lowered:
                _append_action(
                    actions,
                    seen_commands,
                    Action(
                        command="files.search",
                        args={
                            key: value
                            for key, value in {
                                "query": search_term or query,
                                "limit": _extract_limit(query, default=5),
                                "root": _infer_search_root(query),
                                "kind": _infer_search_kind(query),
                            }.items()
                            if value is not None
                        },
                        confidence=0.8,
                    ),
                )
            elif "open" in lowered and file_path:
                _append_action(actions, seen_commands, Action(command="files.open", args={"path": file_path}, confidence=0.78))
        if "workflow" in lowered and not any(action.command == "run" for action in actions) and workflow_name:
            _append_action(actions, seen_commands, Action(command="run", args={"workflow_name": workflow_name}, confidence=0.91))

        if any(term in lowered for term in ("wifi", "wi-fi", "wireless", "network")) and "network.wifi.status" in context.available_commands:
            if any(term in lowered for term in ("diagnose", "diagnostic", "check wifi", "check wi-fi", "wifi health", "wifi info")) and "network.wifi.diagnose" in context.available_commands:
                _append_action(actions, seen_commands, Action(command="network.wifi.diagnose", args={}, confidence=0.91))
            if any(term in lowered for term in ("current network", "connected network", "status", "what network", "which network", "on wifi")):
                _append_action(actions, seen_commands, Action(command="network.wifi.status", args={}, confidence=0.91))
            if any(term in lowered for term in ("available networks", "nearby networks", "scan", "list networks", "show networks")) and "network.wifi.list" in context.available_commands:
                _append_action(actions, seen_commands, Action(command="network.wifi.list", args={}, confidence=0.9))
            if "disconnect" in lowered and "network.wifi.disconnect" in context.available_commands:
                _append_action(actions, seen_commands, Action(command="network.wifi.disconnect", args={}, confidence=0.88))
            if "connect" in lowered and "network.wifi.connect" in context.available_commands:
                ssid = _extract_network_ssid(query)
                if ssid:
                    _append_action(actions, seen_commands, Action(command="network.wifi.connect", args={"ssid": ssid}, confidence=0.86))

        if any(term in lowered for term in ("connected devices", "device inventory", "what is connected", "connected hardware")) and "devices.connected" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="devices.connected", args={}, confidence=0.9))
        if "usb" in lowered and "devices.usb" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="devices.usb", args={}, confidence=0.9))
        bluetooth_connected_query = any(
            term in lowered
            for term in (
                "bluetooth connected",
                "connected bluetooth",
                "bluetooth devices connected",
                "bluetooth devices are connected",
                "connected bluetooth devices",
                "paired bluetooth",
            )
        )
        if bluetooth_connected_query and "devices.bluetooth-connected" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="devices.bluetooth-connected", args={}, confidence=0.91))
        if "bluetooth" in lowered and not bluetooth_connected_query and "devices.bluetooth" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="devices.bluetooth", args={}, confidence=0.9))

        if any(term in lowered for term in ("processes", "running processes", "what is running", "apps running", "system processes")) and "processes" in context.available_commands:
            include_cmdline = any(term in lowered for term in ("command line", "cmdline", "full command", "arguments"))
            args: dict[str, Any] = {"limit": _extract_limit(query, default=5)}
            if include_cmdline:
                args["include_command_line"] = True
            _append_action(actions, seen_commands, Action(command="processes", args=args, confidence=0.93))

        if any(term in lowered for term in ("largest files", "biggest files", "large files", "heaviest files")) and "storage.largest-files" in context.available_commands:
            storage_path = _infer_storage_path(query)
            args: dict[str, Any] = {}
            if storage_path is not None:
                args["path"] = storage_path
            _append_action(actions, seen_commands, Action(command="storage.largest-files", args=args, confidence=0.9))
        if _is_storage_breakdown_intent(lowered) and "storage.breakdown" in context.available_commands:
            storage_path = _infer_storage_path(query)
            args = {}
            if storage_path is not None:
                args["path"] = storage_path
            _append_action(actions, seen_commands, Action(command="storage.breakdown", args=args, confidence=0.9))

        if (
            any(term in lowered for term in ("time spent", "computer time", "screen time", "active time", "idle time", "how much time"))
            or ("yesterday" in lowered and any(term in lowered for term in ("time", "active", "idle", "computer", "screen")))
        ) and "stats.yesterday" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="stats.yesterday", args={}, confidence=0.95))
        if (
            any(term in lowered for term in ("last week", "this week", "week", "weekly"))
            and any(term in lowered for term in ("time", "active", "idle", "computer", "screen", "productivity"))
            and "stats.week" in context.available_commands
        ):
            _append_action(actions, seen_commands, Action(command="stats.week", args={}, confidence=0.94))
        if any(term in lowered for term in ("insight", "insights", "productivity", "focus", "distraction", "app usage", "most productive", "chrome vs vscode")) and "insights" in context.available_commands:
            _append_action(actions, seen_commands, Action(command="insights", args={}, confidence=0.92))

        if any(term in lowered for term in ("what did i do", "what have i done", "recent commands", "command history", "show history", "history log")):
            _append_action(actions, seen_commands, Action(command="history", args={"since_hours": 24, "limit": 25}, confidence=0.92))

        if not actions:
            _append_action(actions, seen_commands, Action(command="version", args={}, confidence=0.4))

        actions = self._normalize_actions_for_query(query, actions)
        return ActionPlan(actions=actions, source="heuristic", rationale="Heuristic fallback plan.", confidence=_plan_confidence(actions))

    @staticmethod
    def _extract_json(raw: str) -> dict[str, Any]:
        text = raw.strip()
        if text.startswith("```"):
            text = text.strip("`")
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise LLMError("LLM response did not contain JSON.")
        return json.loads(text[start : end + 1])

    def _validate_plan_payload(self, payload: dict[str, Any]) -> list[Action]:
        if not isinstance(payload, dict):
            raise LLMError("Plan payload must be an object.")
        actions_data = payload.get("actions")
        if not isinstance(actions_data, list):
            raise LLMError("Plan payload did not contain an actions list.")

        actions: list[Action] = []
        for index, item in enumerate(actions_data):
            if not isinstance(item, dict):
                raise LLMError(f"Action {index} must be an object.")
            command = item.get("command")
            args = item.get("args", {})
            if not isinstance(command, str) or not command.strip():
                raise LLMError(f"Action {index} must include a non-empty command string.")
            if not isinstance(args, dict):
                raise LLMError(f"Action {index} must include an args object.")
            confidence = _normalize_confidence(item.get("confidence"), default=0.8)
            actions.append(Action(command=command.strip(), args=args, confidence=confidence))

        if not actions:
            raise LLMError("Plan payload did not contain valid actions.")
        return actions

    def _normalize_actions_for_query(self, query: str, actions: list[Action]) -> list[Action]:
        lowered = query.lower()
        if _is_command_usage_question(lowered):
            return [Action(command="prefs.analyze", args={"question": query}, confidence=0.95)]
        if _is_preferences_question_intent(lowered) and not _is_preferences_recall_intent(lowered):
            return [Action(command="prefs.analyze", args={"question": query}, confidence=0.95)]
        if _is_storage_breakdown_intent(lowered):
            args: dict[str, Any] = {}
            storage_path = _infer_storage_path(query)
            if storage_path is not None:
                args["path"] = storage_path
            return [Action(command="storage.breakdown", args=args, confidence=0.95)]
        if _is_preferences_recall_intent(lowered):
            return [Action(command="prefs.show", args={"summary": True}, confidence=0.95)]

        normalized: list[Action] = []
        for action in actions:
            if action.command == "urls.open":
                normalized.append(
                    Action(
                        command=action.command,
                        args=self._normalize_urls_open_args(query, action.args),
                        confidence=action.confidence,
                    )
                )
                continue
            normalized.append(action)
        return normalized

    @staticmethod
    def _normalize_urls_open_args(query: str, args: dict[str, Any]) -> dict[str, Any]:
        normalized = dict(args) if isinstance(args, dict) else {}
        alias = normalized.get("alias")
        url = normalized.get("url")

        alias_text = alias.strip() if isinstance(alias, str) else ""
        url_text = url.strip() if isinstance(url, str) else ""

        if alias_text and url_text:
            lowered = query.lower()
            if "alias" in lowered and "http" not in lowered:
                normalized.pop("url", None)
            else:
                normalized.pop("alias", None)
            return normalized

        if not alias_text and not url_text:
            extracted_url = _extract_url(query)
            extracted_alias = _extract_url_alias(query)
            if isinstance(extracted_url, str) and extracted_url.strip():
                normalized["url"] = extracted_url.strip()
            elif isinstance(extracted_alias, str) and extracted_alias.strip():
                normalized["alias"] = extracted_alias.strip()
        return normalized

    @staticmethod
    def _fallback_summary(plan: ActionPlan, executed_steps: list[dict[str, Any]]) -> str:
        meeting_summary = _meeting_flow_summary(executed_steps)
        if meeting_summary is not None:
            return meeting_summary

        parts = ["Here’s what I found."]
        highlights: list[str] = []
        ran_commands: list[str] = []
        for step in executed_steps:
            status = step.get("status", "unknown")
            command = step.get("command", "unknown")
            if isinstance(command, str):
                ran_commands.append(command)
            data = step.get("result", {}).get("data", {}) if isinstance(step.get("result"), dict) else {}
            if command == "cpu" and isinstance(data, dict) and isinstance(data.get("percent"), (int, float)):
                highlights.append(f"CPU at {data['percent']}%.")
            elif command == "memory" and isinstance(data, dict):
                virtual = data.get("virtual", {})
                if isinstance(virtual, dict) and isinstance(virtual.get("percent"), (int, float)):
                    highlights.append(f"Memory at {virtual['percent']}%.")
            elif command == "disk" and isinstance(data, dict) and isinstance(data.get("percent"), (int, float)):
                highlights.append(f"Disk at {data['percent']}%.")
            elif command == "history" and isinstance(data, dict):
                entries = data.get("entries", [])
                if isinstance(entries, list):
                    recent_commands = [
                        entry.get("command")
                        for entry in entries
                        if isinstance(entry, dict) and isinstance(entry.get("command"), str)
                    ]
                    if recent_commands:
                        highlights.append("Recent activity: " + ", ".join(recent_commands[:5]) + ".")
            elif command == "network.wifi.status" and isinstance(data, dict):
                network_name = data.get("current_network")
                if isinstance(network_name, str) and network_name.strip():
                    highlights.append(f"Connected to {network_name}.")
                else:
                    highlights.append("Wi-Fi is not connected.")
            elif command == "network.wifi.list" and isinstance(data, dict):
                count = data.get("count")
                if isinstance(count, int):
                    highlights.append(f"Found {count} nearby networks.")
            elif command == "devices.connected" and isinstance(data, dict):
                total = data.get("total")
                if isinstance(total, int):
                    highlights.append(f"Found {total} connected device records.")
            elif command == "storage.largest-files" and isinstance(data, dict):
                files = data.get("files", [])
                if isinstance(files, list) and files:
                    top = files[0]
                    if isinstance(top, dict) and isinstance(top.get("path"), str):
                        highlights.append(f"Largest file: {top['path']}.")
            elif command == "storage.breakdown" and isinstance(data, dict):
                filesystem = data.get("filesystem", {})
                if isinstance(filesystem, dict):
                    row = filesystem.get("row", {})
                    if isinstance(row, dict):
                        mounted_on = row.get("Mounted") or row.get("Mounted on")
                        capacity = row.get("Capacity")
                        if isinstance(mounted_on, str) and isinstance(capacity, str):
                            highlights.append(f"Filesystem {mounted_on} is at {capacity} capacity.")
            elif command == "screenshot.take" and isinstance(data, dict):
                mode = data.get("mode")
                output_path = data.get("output_path")
                opened = data.get("opened")
                if isinstance(output_path, str) and output_path.strip():
                    if opened is True:
                        highlights.append(f"Saved screenshot to {output_path} and opened it.")
                    else:
                        highlights.append(f"Saved screenshot to {output_path}.")
                elif mode == "clipboard":
                    highlights.append("Captured screenshot to clipboard.")
        if highlights:
            parts.append(" ".join(highlights[:2]))
        if ran_commands:
            command_summary = ", ".join(ran_commands[:4])
            parts[0] = f"I ran {command_summary}."
        return " ".join(parts[:2]) if len(parts) > 2 else " ".join(parts)

    @staticmethod
    def _build_user_prompt(query: str, context: AgentContext) -> str:
        return json.dumps(
            {
                "query": query,
                "recent_memory": context.recent_memory[-8:],
                "recent_usage": context.recent_usage,
                "preferences": context.preferences[-2000:],
                "available_commands": context.available_commands,
                "available_workflows": context.available_workflows,
                "available_aliases": context.available_aliases,
                "instructions": "Return JSON only. Prefer the smallest useful action plan.",
            },
            indent=2,
            default=str,
        )


def _meeting_flow_summary(executed_steps: list[dict[str, Any]]) -> str | None:
    saw_agenda_command = False
    saw_guard_command = False
    for step in executed_steps:
        if not isinstance(step, dict):
            continue
        command = step.get("command")
        if command == "pim.calendar-agenda":
            saw_agenda_command = True
        elif command == "pim.meeting-guard":
            saw_guard_command = True

    if not saw_agenda_command and not saw_guard_command:
        return None

    waiting_line = "I am going into waiting mode and will open Zoom at meeting time."
    return f"I ran pim.calendar-agenda, pim.meeting-guard. {waiting_line}"


def _strip_keep_going_filler(summary: str) -> str:
    if not isinstance(summary, str):
        return ""
    cleaned = summary
    filler_patterns = (
        r"If you'd like, I can keep going[^.]*\.?",
        r"I can keep going[^.]*\.?",
        r"I can keep refining[^.]*\.?",
    )
    for pattern in filler_patterns:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def _extract_search_term(query: str) -> str | None:
    if '"' in query:
        parts = query.split('"')
        if len(parts) >= 3 and parts[1].strip():
            return parts[1].strip()
    words = [word for word in query.replace("?", "").split() if len(word) > 2]
    return words[-1] if words else None


def _extract_quoted_text(query: str) -> str | None:
    if '"' in query:
        parts = query.split('"')
        if len(parts) >= 3 and parts[1].strip():
            return parts[1].strip()
    return None


def _extract_path_candidate(query: str) -> str | None:
    quoted = _extract_quoted_text(query)
    if quoted and _looks_like_path(quoted):
        return str(Path(quoted).expanduser())

    lowered = query.lower()
    symbolic_paths = {
        "preferences": Path("data/preferences.md"),
        "preference": Path("data/preferences.md"),
        "prefs": Path("data/preferences.md"),
        "memory log": Path("data/memory.md"),
        "memory.md": Path("data/memory.md"),
        "readme": Path("README.md"),
        "pyproject": Path("pyproject.toml"),
    }
    for phrase, path in symbolic_paths.items():
        if phrase in lowered:
            return str((Path.cwd() / path).expanduser())

    tokens = [token.strip(",.") for token in query.split()]
    for token in tokens:
        if _looks_like_path(token):
            return str(Path(token).expanduser())
    return None


def _looks_like_path(value: str) -> bool:
    return value.startswith(("~", "/", "./", "../")) or "/" in value or value.endswith(
        (".md", ".json", ".jsonl", ".txt", ".py", ".toml", ".yaml", ".yml", ".csv")
    )


def _normalize_confidence(value: Any, *, default: float) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, confidence))


def _plan_confidence(actions: list[Action]) -> float:
    if not actions:
        return 0.0
    return round(sum(action.confidence for action in actions) / len(actions), 3)


def _append_action(actions: list[Action], seen_commands: set[str], action: Action) -> None:
    if action.command in seen_commands:
        return
    actions.append(action)
    seen_commands.add(action.command)


def _match_workflow_name(query: str, available_workflows: list[str]) -> str | None:
    lowered = query.lower()
    for workflow_name in available_workflows:
        if workflow_name.lower() in lowered:
            return workflow_name
    return None


def _match_aliases(query: str, available_aliases: list[dict[str, Any]]) -> list[Action]:
    lowered = query.lower()
    actions: list[Action] = []
    seen: set[str] = set()
    for alias in available_aliases:
        name = alias.get("name")
        command = alias.get("command")
        args = alias.get("args", {})
        if not isinstance(name, str) or not isinstance(command, str) or not isinstance(args, dict):
            continue
        if name.lower() not in lowered:
            continue
        key = f"{command}:{args}"
        if key in seen:
            continue
        seen.add(key)
        actions.append(Action(command=command, args=args, confidence=0.9))
    return actions


def _extract_network_ssid(query: str) -> str | None:
    quoted = _extract_quoted_text(query)
    if quoted:
        return quoted.strip()

    lowered = query.lower()
    markers = (
        "connect to ",
        "connect ",
        "join ",
        "join to ",
        "join network ",
        "on wifi ",
        "to wifi ",
    )
    for marker in markers:
        idx = lowered.find(marker)
        if idx == -1:
            continue
        candidate = query[idx + len(marker) :].strip(" \"'.,")
        candidate = re.split(r"\b(?:please|with|using|and)\b", candidate, maxsplit=1)[0].strip(" \"'.,")
        if candidate:
            return candidate
    return None


def _infer_storage_path(query: str) -> str | None:
    lowered = query.lower()
    home = Path.home()
    candidates: list[tuple[str, Path]] = [
        ("downloads", home / "Downloads"),
        ("desktop", home / "Desktop"),
        ("documents", home / "Documents"),
        ("pictures", home / "Pictures"),
        ("movies", home / "Movies"),
        ("music", home / "Music"),
        ("applications", home / "Applications"),
        ("home", home),
    ]
    for marker, path in candidates:
        if marker in lowered:
            return str(path)
    if "largest files" in lowered or "biggest files" in lowered or "large files" in lowered:
        return str(home / "Downloads")
    return None


def _is_storage_breakdown_intent(lowered_query: str) -> bool:
    breakdown_markers = (
        "disk breakdown",
        "storage breakdown",
        "disk layout",
        "space breakdown",
        "breakdown of disk",
        "breakdown of storage",
        "directory usage breakdown",
        "folder usage breakdown",
    )
    if any(marker in lowered_query for marker in breakdown_markers):
        return True

    has_breakdown = "breakdown" in lowered_query
    has_storage_or_disk = "storage" in lowered_query or "disk" in lowered_query
    has_directory_usage = any(term in lowered_query for term in ("directory usage", "folder usage", "directories", "folders"))
    return has_breakdown and (has_storage_or_disk or has_directory_usage)


def _extract_limit(query: str, *, default: int = 5) -> int:
    lowered = query.lower()
    matches = re.findall(r"\b(?:top\s+)?(\d{1,3})\b", lowered)
    for match in matches:
        try:
            value = int(match)
        except ValueError:
            continue
        if 1 <= value <= 100:
            return value
    return default


def _infer_search_root(query: str) -> str | None:
    lowered = query.lower()
    home = Path.home()
    candidates: list[tuple[str, Path]] = [
        ("downloads", home / "Downloads"),
        ("desktop", home / "Desktop"),
        ("documents", home / "Documents"),
        ("pictures", home / "Pictures"),
        ("movies", home / "Movies"),
        ("music", home / "Music"),
        ("applications", home / "Applications"),
        ("home", home),
    ]
    for marker, path in candidates:
        if marker in lowered:
            return str(path)
    return None


def _infer_search_kind(query: str) -> str | None:
    lowered = query.lower()
    if any(term in lowered for term in ("directory", "directories", "folder", "folders")):
        return "directory"
    if any(term in lowered for term in ("file", "files")):
        return "file"
    return None


def _is_non_file_open_request(lowered_query: str) -> bool:
    return any(
        term in lowered_query
        for term in (
            "chrome",
            "browser",
            "website",
            "site",
            "url",
            "alias",
            "open app",
            "launch app",
            "application",
            "calendar",
            "reminder",
            "alarm",
            "note",
            "screenshot",
        )
    )


def _extract_url(query: str) -> str | None:
    match = re.search(r"https?://\S+", query)
    if match:
        return match.group(0).rstrip(".,)")
    return None


def _extract_url_alias(query: str) -> str | None:
    quoted = _extract_quoted_text(query)
    if quoted and "http" not in quoted.lower():
        return quoted.strip()
    lowered = query.lower()
    marker_match = re.search(r"\balias\s+([a-z0-9][a-z0-9_-]*)\b", lowered)
    if marker_match:
        return marker_match.group(1).strip()
    if "open chrome" in lowered or "open browser" in lowered:
        tail = lowered
        for marker in ("open chrome", "open browser", "launch chrome", "launch browser"):
            idx = tail.find(marker)
            if idx >= 0:
                tail = tail[idx + len(marker) :].strip()
                break
        for stop in (" using ", " from ", " with ", " url", " website", " site"):
            tail = tail.split(stop, 1)[0].strip()
        parts = [part for part in re.split(r"\s+", tail) if part and part not in {"the", "a", "an", "alias"}]
        if parts:
            return parts[-1]
    return None


def _infer_screenshot_mode(query: str) -> str | None:
    lowered = query.lower()
    if "clipboard" in lowered or "copy screenshot" in lowered:
        return "clipboard"
    if "window" in lowered:
        return "window"
    if any(term in lowered for term in ("area", "selection", "region", "select")):
        return "area"
    if any(term in lowered for term in ("full", "entire screen", "whole screen")):
        return "full"
    return None


def _is_app_open_intent(query: str) -> bool:
    lowered = query.lower()
    direct_markers = (
        "open app",
        "launch app",
        "open application",
        "launch application",
        "open chrome",
        "launch chrome",
        "open safari",
        "launch safari",
        "open finder",
        "open notes",
    )
    if any(marker in lowered for marker in direct_markers):
        return True
    # Examples: "open the calendar app", "launch calendar application"
    if re.search(r"\b(?:open|launch)\s+(?:the\s+)?[\w .'-]+\s+(?:app|application)\b", lowered):
        return True
    return False


def _is_app_close_intent(query: str) -> bool:
    lowered = query.lower()
    direct_markers = (
        "close app",
        "quit app",
        "close application",
        "quit application",
        "close notes",
        "quit notes",
        "close chrome",
        "quit chrome",
        "close finder",
        "quit finder",
    )
    if any(marker in lowered for marker in direct_markers):
        return True
    # Examples: "close notes app", "quit the calendar application"
    if re.search(r"\b(?:close|quit)\s+(?:the\s+)?[\w .'-]+\s+(?:app|application)\b", lowered):
        return True
    return False


def _extract_app_name(query: str, *, action: str) -> str | None:
    quoted = _extract_quoted_text(query)
    if quoted:
        return quoted
    lowered = query.lower()
    named_apps = {
        "chrome": "Google Chrome",
        "google chrome": "Google Chrome",
        "safari": "Safari",
        "finder": "Finder",
        "notes": "Notes",
        "calendar": "Calendar",
        "reminders": "Reminders",
        "terminal": "Terminal",
        "vscode": "Visual Studio Code",
        "visual studio code": "Visual Studio Code",
    }
    for key, value in named_apps.items():
        if key in lowered:
            return value
    marker = "close app" if action == "close" else "open app"
    idx = lowered.find(marker)
    if idx >= 0:
        tail = query[idx + len(marker) :].strip(" \"'.,")
        if tail:
            return tail
    marker = "quit app" if action == "close" else "launch app"
    idx = lowered.find(marker)
    if idx >= 0:
        tail = query[idx + len(marker) :].strip(" \"'.,")
        if tail:
            return tail
    return None


def _extract_title_and_when(query: str, *, mode: str) -> tuple[str | None, str | None]:
    quoted = re.findall(r'"([^"]+)"', query)
    if len(quoted) >= 2:
        return quoted[0].strip(), quoted[1].strip()

    lowered = query.lower()
    when_markers = (
        " tomorrow ",
        " today ",
        " tonight ",
        " next ",
        " at ",
        " on ",
        " in ",
    )
    padded = f" {query.strip()} "
    lower_padded = f" {lowered.strip()} "

    split_index = -1
    for marker in when_markers:
        idx = lower_padded.find(marker)
        if idx > 0:
            split_index = idx
            break
    if split_index == -1:
        return None, None

    title_part = padded[:split_index].strip()
    when_part = padded[split_index:].strip()
    prefixes = {
        "calendar": ("add to calendar", "calendar event", "create event", "schedule event"),
        "reminder": ("remind me to", "set reminder", "add reminder", "remind me"),
        "alarm": ("set alarm", "alarm for", "create alarm"),
    }
    for prefix in prefixes.get(mode, ()):
        if title_part.lower().startswith(prefix):
            title_part = title_part[len(prefix) :].strip(" :,-")
            break

    if mode == "calendar":
        title_part = re.sub(r"^(?:add|create|schedule)\s+", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"^(?:an?|the)\s+", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"\bevent\s+(?:to|in|on)\s+calend[ae]r\s*(?:for)?\s*$", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"\bto\s+calend[ae]r\s*(?:for)?\s*$", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"\bcalendar\s+event\s*$", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"\bfor\s*$", "", title_part, flags=re.IGNORECASE)
        if not title_part.strip():
            title_part = "Calendar Event"

    if mode == "reminder":
        title_part = re.sub(r"^(?:add|create|set)\s+", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"^(?:an?\s+)?reminder\s*(?:to)?\s*", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"^(?:me\s+to)\s*", "", title_part, flags=re.IGNORECASE)
        title_part = re.sub(r"^to\s+", "", title_part, flags=re.IGNORECASE)
        if not title_part.strip():
            title_part = "Reminder"

    if mode == "alarm" and not title_part:
        title_part = "Alarm"
    if mode == "alarm" and title_part.lower().startswith("for "):
        title_part = title_part[4:].strip()
    if mode == "alarm" and title_part.lower() in {"alarm", "an alarm"}:
        title_part = "Alarm"

    title_result = title_part.strip() if title_part.strip() else None
    when_result = when_part.strip() if when_part.strip() else None
    return title_result, when_result


def _extract_note_payload(query: str) -> tuple[str | None, str | None]:
    quoted = re.findall(r'"([^"]+)"', query)
    if len(quoted) >= 2:
        return quoted[0].strip(), quoted[1].strip()
    if len(quoted) == 1:
        body = quoted[0].strip()
        if body:
            return "Pluto Note", body

    lowered = query.lower()
    for marker in ("add note", "create note", "take a note", "make a note"):
        idx = lowered.find(marker)
        if idx >= 0:
            body = query[idx + len(marker) :].strip(" :,-")
            if body:
                return "Pluto Note", body
    return None, None


def _extract_lead_minutes(query: str, *, default: int = 5) -> int:
    match = re.search(r"(\d{1,3})\s*(?:minute|minutes|min)\b", query, flags=re.IGNORECASE)
    if match is None:
        return default
    value = int(match.group(1))
    if value < 0:
        return default
    if value > 120:
        return 120
    return value


def _is_calendar_agenda_intent(lowered_query: str) -> bool:
    phrases = (
        "what's on my calendar",
        "whats on my calendar",
        "what is on my calendar",
        "what's on calendar",
        "whats on calendar",
        "what is on calendar",
        "calendar today",
        "today calendar",
        "today's calendar",
        "todays calendar",
        "show my calendar",
        "show calendar",
        "agenda today",
    )
    if any(term in lowered_query for term in phrases):
        return True
    return ("calendar" in lowered_query or "calender" in lowered_query) and any(
        token in lowered_query for token in ("what", "show", "agenda", "today")
    )


def _is_meeting_guard_intent(lowered_query: str) -> bool:
    if "zoom" not in lowered_query:
        return False
    if "meeting" not in lowered_query:
        return False
    if "before" not in lowered_query:
        return False
    return any(token in lowered_query for token in ("open", "launch"))


def _is_calendar_add_intent(lowered_query: str) -> bool:
    explicit_terms = (
        "add to calendar",
        "add to calender",
        "calendar event",
        "calender event",
        "create event",
        "schedule event",
        "event to calendar",
        "event to calender",
    )
    if any(term in lowered_query for term in explicit_terms):
        return True

    action_words = ("add", "create", "schedule")
    has_action = any(word in lowered_query for word in action_words)
    has_event = "event" in lowered_query
    has_calendar_word = ("calendar" in lowered_query) or ("calender" in lowered_query)
    return has_action and has_event and has_calendar_word


def _is_reminder_add_intent(lowered_query: str) -> bool:
    explicit_terms = (
        "remind me",
        "set reminder",
        "add reminder",
        "create reminder",
        "new reminder",
    )
    if any(term in lowered_query for term in explicit_terms):
        return True
    has_action = any(term in lowered_query for term in ("remind", "add", "set", "create"))
    return has_action and "reminder" in lowered_query


def _is_alarm_set_intent(lowered_query: str) -> bool:
    explicit_terms = (
        "set alarm",
        "alarm for",
        "create alarm",
        "wake me",
        "wake-up",
        "wake up",
    )
    if any(term in lowered_query for term in explicit_terms):
        return True
    has_action = any(term in lowered_query for term in ("set", "create", "schedule"))
    return has_action and "alarm" in lowered_query


def _is_note_add_intent(lowered_query: str) -> bool:
    explicit_terms = (
        "add note",
        "create note",
        "take a note",
        "make a note",
        "write a note",
        "write note",
        "note this",
    )
    return any(term in lowered_query for term in explicit_terms)


def _is_preferences_recall_intent(lowered_query: str) -> bool:
    recall_terms = (
        "what preferences",
        "what do you know about me",
        "what do you know",
        "my preferences",
        "preference notes",
        "what i prefer",
        "my likes",
        "what i like",
    )
    if any(term in lowered_query for term in recall_terms):
        return True
    return any(token in lowered_query for token in ("show", "display", "view")) and "preferences" in lowered_query


def _is_preferences_question_intent(lowered_query: str) -> bool:
    if "prefs" not in lowered_query and "preference" not in lowered_query and "preferences" not in lowered_query:
        return False
    question_markers = (
        " if ",
        " do i ",
        " did i ",
        " how many",
        "what ",
        "which ",
        "can you tell",
    )
    return any(marker in f" {lowered_query} " for marker in question_markers)


def _is_command_usage_question(lowered_query: str) -> bool:
    return bool(re.search(r"how many times(?:\s+did\s+i)?\s+use\s+[a-z0-9_.-]+(?:\s+command)?", lowered_query))
