from __future__ import annotations

from typing import Any


def build_memory_snapshot(command_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    status = str(payload.get("status", "ok"))
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip():
        message = "Command completed."

    if _is_compact_payload(payload):
        summary = humanize_summary(command_key, payload.get("summary"), fallback=message)
        highlights = _string_list(payload.get("highlights"))
        issues = _string_list(payload.get("issues"))
        return {
            "summary": summary,
            "highlights": highlights,
            "issues": issues,
            "result": {
                "status": status,
                "summary": summary,
                "highlights": highlights,
                "issues": issues,
            },
        }

    data = payload.get("data")
    if not isinstance(data, dict):
        data = {}

    summary = message if status != "ok" else _summary_for_command(command_key, data, message)
    summary = humanize_summary(command_key, summary, fallback=message)
    highlights = _highlights_for_command(command_key, data)
    issues = []
    if status != "ok":
        issues.append(message)

    result: dict[str, Any] = {
        "status": status,
        "summary": summary,
    }
    if highlights:
        result["highlights"] = highlights[:5]
    if issues:
        result["issues"] = issues[:5]
    return {
        "summary": summary,
        "highlights": highlights[:5],
        "issues": issues[:5],
        "result": result,
    }


def _is_compact_payload(payload: dict[str, Any]) -> bool:
    return "summary" in payload and "data" not in payload


def _summary_for_command(command_key: str, data: dict[str, Any], fallback: str) -> str:
    if command_key == "cpu":
        percent = data.get("percent")
        if isinstance(percent, (int, float)):
            if percent >= 75:
                return f"CPU is running hot at {percent:.1f}%."
            if percent >= 40:
                return f"CPU looks moderately busy at {percent:.1f}%."
            return f"CPU looks calm at {percent:.1f}%."
    elif command_key == "memory":
        virtual = data.get("virtual", {})
        if isinstance(virtual, dict):
            percent = virtual.get("percent")
            if isinstance(percent, (int, float)):
                if percent >= 80:
                    return f"Memory is tight at {percent:.1f}% usage."
                if percent >= 50:
                    return f"Memory is moderately used at {percent:.1f}%."
                return f"Memory is in good shape at {percent:.1f}%."
    elif command_key == "disk":
        percent = data.get("percent")
        path = data.get("path")
        if isinstance(percent, (int, float)) and path is not None:
            if percent >= 85:
                return f"Disk usage is high at {percent:.1f}% on {path}."
            if percent >= 50:
                return f"Disk usage is moderate at {percent:.1f}% on {path}."
            return f"Disk usage looks healthy at {percent:.1f}% on {path}."
    elif command_key == "processes":
        count = data.get("count")
        source = data.get("source")
        if isinstance(count, int):
            if count == 0:
                return "I couldn’t collect running processes in this environment."
            if isinstance(source, str) and source.strip():
                return f"I found {count} running processes using {source.strip()}."
            return f"I found {count} running processes."
    if command_key == "storage.largest-files":
        count = data.get("count")
        root = data.get("path")
        if isinstance(count, int) and root is not None:
            if count == 0:
                return f"I didn’t find any files under {root}."
            return f"I checked {root} and found {count} large files."
    elif command_key == "storage.breakdown":
        count = data.get("count")
        root = data.get("path")
        if isinstance(count, int) and root is not None:
            if count == 0:
                return f"I couldn’t collect directory data for {root}."
            return f"I reviewed {count} directories under {root}."
    elif command_key in {"devices.usb", "devices.bluetooth", "devices.bluetooth-connected"}:
        count = data.get("count")
        if isinstance(count, int):
            noun_map = {
                "devices.usb": "USB devices",
                "devices.bluetooth": "Bluetooth devices",
                "devices.bluetooth-connected": "connected Bluetooth devices",
            }
            noun = noun_map.get(command_key, "devices")
            if count == 0:
                return f"I didn’t find any {noun.lower()} connected right now."
            return f"I found {count} {noun.lower()} connected right now."
    elif command_key == "devices.connected":
        total = data.get("total")
        if isinstance(total, int):
            if total == 0:
                return "I couldn’t find any connected device records."
            return f"I checked your connected hardware and found {total} records."
    elif command_key == "network.wifi.status":
        current_network = data.get("current_network")
        state = data.get("connection_state")
        if isinstance(current_network, str) and current_network.strip():
            return f"You’re connected to {current_network}."
        if state == "disconnected":
            return "Wi-Fi is available, but you’re not connected."
        return "I couldn’t detect a Wi-Fi interface."
    elif command_key == "network.wifi.list":
        count = data.get("count")
        if isinstance(count, int):
            if count == 0:
                return "I couldn’t see any nearby Wi-Fi networks right now."
            return f"I found {count} nearby Wi-Fi networks."
    elif command_key == "network.wifi.diagnose":
        recommendation = data.get("recommendation")
        if isinstance(recommendation, str) and recommendation.strip():
            return recommendation.strip()
    elif command_key == "prefs.analyze":
        analyzed_entries = data.get("analyzed_entries")
        insight_count = data.get("insight_count")
        if isinstance(analyzed_entries, int) and isinstance(insight_count, int):
            insights = data.get("insights", [])
            if isinstance(insights, list) and insights:
                first = insights[0]
                if isinstance(first, str) and first.strip():
                    return f"I reviewed {analyzed_entries} memory entries and found {insight_count} patterns. {first.strip().rstrip('.')}"
            return f"I reviewed {analyzed_entries} memory entries and found {insight_count} patterns."
    elif command_key == "history":
        count = data.get("count")
        if isinstance(count, int):
            return f"I pulled up {count} recent commands."
    elif command_key == "prefs.show":
        return "I opened your preferences."
    elif command_key == "prefs.add":
        return "I added that preference."
    elif command_key == "workflows.list":
        count = data.get("count")
        if isinstance(count, int):
            return "I found no workflows yet." if count == 0 else f"I found {count} workflows."
    elif command_key == "version":
        version = data.get("version")
        if isinstance(version, str) and version.strip():
            return f"Version {version.strip()}."
    elif command_key == "stats.yesterday":
        active_time = data.get("active_time")
        idle_time = data.get("idle_time")
        if isinstance(active_time, str) and isinstance(idle_time, str):
            return f"I tracked yesterday's computer time: {active_time} active and {idle_time} idle."
    elif command_key == "stats.week":
        total_time = data.get("total_active_time")
        avg_time = data.get("avg_active_time")
        if isinstance(total_time, str) and isinstance(avg_time, str):
            return f"I summarized last week's computer time: {total_time} total and {avg_time}/day on average."
    elif command_key == "insights":
        most_productive = data.get("most_productive")
        biggest_distraction = data.get("biggest_distraction")
        deep_work_avg = data.get("deep_work_avg")
        if isinstance(most_productive, str) and isinstance(biggest_distraction, str) and isinstance(deep_work_avg, str):
            return f"I reviewed your activity patterns: most productive {most_productive}, biggest distraction {biggest_distraction}, deep work average {deep_work_avg}."
    return _limit_text(fallback, default="Command completed.")


def _highlights_for_command(command_key: str, data: dict[str, Any]) -> list[str]:
    highlights: list[str] = []
    if command_key == "storage.largest-files":
        files = data.get("files", [])
        if isinstance(files, list) and files:
            first = files[0]
            if isinstance(first, dict):
                path = first.get("path")
                size = first.get("size_human") or first.get("size_bytes")
                if path is not None and size is not None:
                    highlights.append(f"Largest file: {path} ({size}).")
    elif command_key == "storage.breakdown":
        directories = data.get("directories", [])
        if isinstance(directories, list) and directories:
            first = directories[0]
            if isinstance(first, dict):
                path = first.get("path")
                size = first.get("size_human")
                if path is not None and size is not None:
                    highlights.append(f"Largest directory: {path} ({size}).")
    elif command_key in {"devices.usb", "devices.bluetooth", "devices.bluetooth-connected"}:
        names = _string_list(data.get("device_names"))
        if names:
            highlights.append("Devices: " + ", ".join(names[:3]) + ".")
    elif command_key == "devices.connected":
        usb = data.get("usb", {})
        bluetooth = data.get("bluetooth", {})
        if isinstance(usb, dict) and isinstance(bluetooth, dict):
            usb_count = usb.get("count")
            bluetooth_count = bluetooth.get("count")
            if isinstance(usb_count, int) and isinstance(bluetooth_count, int):
                highlights.append(f"USB: {usb_count}; Bluetooth: {bluetooth_count}.")
    elif command_key == "network.wifi.list":
        networks = data.get("networks", [])
        if isinstance(networks, list) and networks:
            names = [
                item.get("ssid")
                for item in networks[:3]
                if isinstance(item, dict) and isinstance(item.get("ssid"), str)
            ]
            if names:
                highlights.append("Nearby networks: " + ", ".join(names) + ".")
    elif command_key == "prefs.analyze":
        insights = _string_list(data.get("insights"))
        highlights.extend(insights[:3])
        top_commands = data.get("top_commands", [])
        if isinstance(top_commands, list) and top_commands:
            first = top_commands[0]
            if isinstance(first, tuple) and len(first) == 2:
                highlights.append(f"Top command: {first[0]} ({first[1]} uses).")
            elif isinstance(first, list) and len(first) == 2:
                highlights.append(f"Top command: {first[0]} ({first[1]} uses).")
    elif command_key == "stats.yesterday":
        active_time = data.get("active_time")
        idle_time = data.get("idle_time")
        if isinstance(active_time, str) and active_time.strip():
            highlights.append(f"Active time: {active_time}.")
        if isinstance(idle_time, str) and idle_time.strip():
            highlights.append(f"Idle time: {idle_time}.")
        app_usage = data.get("app_usage", [])
        if isinstance(app_usage, list) and app_usage:
            first = app_usage[0]
            if isinstance(first, dict):
                name = first.get("name")
                duration = first.get("duration")
                if isinstance(name, str) and isinstance(duration, str):
                    highlights.append(f"Top app: {name} ({duration}).")
        peak_hours = data.get("peak_hours", [])
        if isinstance(peak_hours, list) and peak_hours:
            first = peak_hours[0]
            if isinstance(first, dict):
                rng = first.get("range")
                if isinstance(rng, str) and rng.strip():
                    highlights.append(f"Peak productivity: {rng}.")
    elif command_key == "stats.week":
        total_time = data.get("total_active_time")
        avg_time = data.get("avg_active_time")
        if isinstance(total_time, str) and total_time.strip():
            highlights.append(f"Total active time: {total_time}.")
        if isinstance(avg_time, str) and avg_time.strip():
            highlights.append(f"Average: {avg_time}/day.")
        app_usage = data.get("app_usage", [])
        if isinstance(app_usage, list) and app_usage:
            first = app_usage[0]
            if isinstance(first, dict):
                name = first.get("name")
                duration = first.get("duration")
                if isinstance(name, str) and isinstance(duration, str):
                    highlights.append(f"Top app: {name} ({duration}).")
        focus_time = data.get("focus_time_per_day")
        if isinstance(focus_time, str) and focus_time.strip():
            highlights.append(f"Focus time: {focus_time}/day.")
    elif command_key == "insights":
        most_productive = data.get("most_productive")
        biggest_distraction = data.get("biggest_distraction")
        deep_work_avg = data.get("deep_work_avg")
        if isinstance(most_productive, str) and most_productive.strip():
            highlights.append(f"Most productive: {most_productive}.")
        if isinstance(biggest_distraction, str) and biggest_distraction.strip():
            distraction_time = data.get("biggest_distraction_time")
            if isinstance(distraction_time, str) and distraction_time.strip():
                highlights.append(f"Biggest distraction: {biggest_distraction} ({distraction_time}).")
            else:
                highlights.append(f"Biggest distraction: {biggest_distraction}.")
        if isinstance(deep_work_avg, str) and deep_work_avg.strip():
            highlights.append(f"Deep work avg: {deep_work_avg}.")
    return highlights


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _limit_text(value: Any, *, default: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return default
    return " ".join(value.split())


def humanize_summary(command_key: str, summary: Any, *, fallback: str) -> str:
    if isinstance(summary, str):
        text = " ".join(summary.split()).strip()
        if not text:
            return fallback
        if text.startswith(("I ", "You ", "Pluto ", "No ", "Found ", "Disconnected", "Connected")):
            return text
        if command_key == "replay":
            lowered = text.lower()
            if "cpu" in lowered:
                return "I replayed the CPU check."
            if "memory" in lowered:
                return "I replayed the memory check."
            if "disk" in lowered:
                return "I replayed the disk check."
            if "largest file" in lowered or "largest files" in lowered:
                return "I replayed the file size check."
            if "process" in lowered:
                return "I replayed the process check."
            return "I replayed the original command."
        legacy_map = {
            "cpu": "I checked CPU usage.",
            "memory": "I checked memory usage.",
            "disk": "I checked disk usage.",
            "processes": "I checked the running processes.",
            "storage.largest-files": "I checked the largest files.",
            "storage.breakdown": "I reviewed storage usage.",
            "prefs.analyze": "I reviewed the memory log for patterns.",
            "network.wifi.status": "I checked Wi-Fi status.",
            "network.wifi.list": "I scanned nearby Wi-Fi networks.",
            "network.wifi.diagnose": "I checked Wi-Fi health.",
            "devices.usb": "I checked USB devices.",
            "devices.bluetooth": "I checked Bluetooth devices.",
            "devices.bluetooth-connected": "I checked connected Bluetooth devices.",
            "devices.connected": "I checked your connected devices.",
            "history": "I pulled up your recent commands.",
            "version": "I checked the Pluto version.",
            "stats.yesterday": "I tracked yesterday's computer time.",
            "stats.week": "I summarized last week's computer time.",
            "insights": "I reviewed your activity patterns.",
            "shell": "I opened the Pluto shell.",
            "repl": "I opened the Pluto shell.",
        }
        if command_key in legacy_map:
            return legacy_map[command_key]
        if text.lower().endswith("collected."):
            return text[:-11].strip() + "."
        return text
    return fallback


def format_gib(bytes_value: Any) -> str | None:
    if not isinstance(bytes_value, (int, float)):
        return None
    return f"{float(bytes_value) / (1024 ** 3):.1f} GB"


def memory_usage_summary(data: dict[str, Any]) -> str | None:
    virtual = data.get("virtual", {})
    if not isinstance(virtual, dict):
        return None
    used = format_gib(virtual.get("used"))
    total = format_gib(virtual.get("total"))
    available = format_gib(virtual.get("available"))
    percent = virtual.get("percent")
    if used and total and available and isinstance(percent, (int, float)):
        return f"Memory is using {used} of {total} with {available} available ({percent:.1f}%)."
    return None


def disk_usage_summary(data: dict[str, Any]) -> str | None:
    used = format_gib(data.get("used"))
    total = format_gib(data.get("total"))
    free = format_gib(data.get("free"))
    percent = data.get("percent")
    path = data.get("path")
    if used and total and free and isinstance(percent, (int, float)) and path is not None:
        return f"Disk on {path} is using {used} of {total} with {free} free ({percent:.1f}%)."
    return None
