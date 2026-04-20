from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from shutil import which
from typing import Any, Annotated

import typer

from pluto.core.errors import NotFoundError, ValidationError
from pluto.core.models import JSONResponse, ok
from pluto.core.registry import CommandRegistry

_AIRPORT_PATH = Path(
    "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport"
)
_MAC_WIFI_PORTS = {"Wi-Fi", "AirPort"}
_BSSID_RE = re.compile(r"(?P<bssid>(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})")


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ValidationError("Wi-Fi controls are only available on macOS.")


def _resolve_command(name: str, *candidates: str) -> str:
    for candidate in candidates:
        if candidate.startswith("/"):
            if Path(candidate).exists():
                return candidate
        else:
            resolved = which(candidate)
            if resolved:
                return resolved
    raise ValidationError(f"Required command '{name}' is not available on this system.")


def _command_exists(*candidates: str) -> bool:
    for candidate in candidates:
        if candidate.startswith("/"):
            if Path(candidate).exists():
                return True
        elif which(candidate):
            return True
    return False


def _run(command: list[str]) -> str:
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise ValidationError(f"Command '{command[0]}' is not available on this system.") from exc
    output = (result.stdout or "").strip()
    error_output = (result.stderr or "").strip()
    if result.returncode != 0:
        raise ValidationError(error_output or output or f"Command '{command[0]}' failed.")
    return output


def _wifi_interface() -> tuple[str, str]:
    networksetup = _resolve_command("networksetup", "networksetup", "/usr/sbin/networksetup")
    output = _run([networksetup, "-listallhardwareports"])
    blocks = re.split(r"\n\s*\n", output)
    for block in blocks:
        label_match = re.search(r"Hardware Port:\s*(.+)", block)
        device_match = re.search(r"Device:\s*(\S+)", block)
        if not label_match or not device_match:
            continue
        label = label_match.group(1).strip()
        lowered = label.lower()
        if label in _MAC_WIFI_PORTS or "wi-fi" in lowered or "wifi" in lowered or "airport" in lowered or "wireless" in lowered:
            return device_match.group(1).strip(), label
    raise NotFoundError("No Wi-Fi interface was found on this Mac.")


def _wifi_interface_optional() -> tuple[str | None, str | None]:
    try:
        return _wifi_interface()
    except NotFoundError:
        return None, None


def _current_network_payload() -> dict[str, Any]:
    try:
        device, label = _wifi_interface()
    except NotFoundError as exc:
        return {
            "interface": None,
            "hardware_port": None,
            "current_network": None,
            "connection_state": "unknown",
            "is_connected": False,
            "raw_output": exc.message,
        }

    networksetup = _resolve_command("networksetup", "networksetup", "/usr/sbin/networksetup")
    raw = _run([networksetup, "-getairportnetwork", device])
    current_network = None
    connection_state = "disconnected"
    match = re.search(r"Current Wi-Fi Network:\s*(.+)", raw)
    if match:
        current_network = match.group(1).strip()
        connection_state = "connected"
    elif "not associated" in raw.lower():
        current_network = None
    else:
        current_network = raw.strip() or None
        if current_network:
            connection_state = "connected"
    payload = {
        "interface": device,
        "hardware_port": label,
        "current_network": current_network,
        "connection_state": connection_state,
        "is_connected": bool(current_network),
        "raw_output": raw,
    }
    payload = _merge_current_network_payload(payload, _scan_connected_with_airport())
    payload = _merge_current_network_payload(payload, _scan_connected_with_ipconfig(device))
    if isinstance(payload.get("current_network"), str) and str(payload.get("current_network")).strip():
        payload["connection_state"] = "connected"
        payload["is_connected"] = True
    elif payload.get("connection_state") != "unknown":
        payload["connection_state"] = "disconnected"
        payload["is_connected"] = False
    return payload


def _parse_airport_scan(output: str) -> list[dict[str, Any]]:
    networks: list[dict[str, Any]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("SSID") or stripped.startswith("WARNING"):
            continue
        match = _BSSID_RE.search(stripped)
        if not match:
            continue
        ssid = stripped[: match.start()].strip() or "<hidden>"
        tail = stripped[match.end() :].strip()
        parts = tail.split()
        if len(parts) < 4:
            continue
        rssi = parts[0]
        channel = parts[1]
        ht = parts[2]
        cc = parts[3]
        security = " ".join(parts[4:]) if len(parts) > 4 else ""
        networks.append(
            {
                "ssid": ssid,
                "bssid": match.group("bssid"),
                "rssi": _safe_int(rssi),
                "channel": channel,
                "ht": ht,
                "cc": cc,
                "security": security or None,
                "raw_line": stripped,
            }
        )
    return networks


def _scan_with_system_profiler() -> list[dict[str, Any]]:
    system_profiler = _resolve_command("system_profiler", "system_profiler", "/usr/sbin/system_profiler")
    raw = _run([system_profiler, "-json", "SPAirPortDataType"])
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return []
    networks = _collect_network_candidates(payload)
    return networks


def _scan_with_preferred_networks(device: str) -> list[dict[str, Any]]:
    networksetup = _resolve_command("networksetup", "networksetup", "/usr/sbin/networksetup")
    raw = _run([networksetup, "-listpreferredwirelessnetworks", device])
    networks: list[dict[str, Any]] = []
    for line in raw.splitlines()[1:]:
        ssid = line.strip()
        if not ssid:
            continue
        networks.append({"ssid": ssid, "security": None, "source": "preferred"})
    return networks


def _collect_network_candidates(value: Any) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            ssid = _extract_ssid_from_dict(node)
            if ssid and ssid not in seen:
                seen.add(ssid)
                candidates.append(
                    {
                        "ssid": ssid,
                        "security": _first_string(node, "security", "Security", "SPAirPort_security"),
                        "source": "system_profiler",
                    }
                )
            for item in node.values():
                if isinstance(item, (dict, list)):
                    walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(value)
    return candidates


def _extract_ssid_from_dict(node: dict[str, Any]) -> str | None:
    for key in (
        "ssid",
        "SSID",
        "SSID_STR",
        "spairport_ssid_str",
        "spairport_network_name",
        "network_name",
    ):
        value = node.get(key)
        if isinstance(value, str):
            candidate = value.strip()
            if _is_plausible_ssid(candidate):
                return candidate
    for key, value in node.items():
        if isinstance(key, str) and "ssid" in key.lower() and isinstance(value, str):
            candidate = value.strip()
            if _is_plausible_ssid(candidate):
                return candidate
    return None


def _is_plausible_ssid(value: str) -> bool:
    if not value:
        return False
    lowered = value.lower()
    if re.fullmatch(r"en\d+", lowered):
        return False
    if re.fullmatch(r"bridge\d+", lowered):
        return False
    if lowered in {"wi-fi", "wifi", "airport", "wireless", "bluetooth"}:
        return False
    if len(value) < 2:
        return False
    return True


def _first_string(node: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _safe_int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None


def _scan_connected_with_airport() -> dict[str, Any]:
    try:
        airport = _resolve_command("airport", str(_AIRPORT_PATH), "airport")
        raw = _run([airport, "-I"])
    except ValidationError:
        return {}

    details: dict[str, Any] = {"airport_details_raw": raw}
    for line in raw.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key_norm = key.strip().lower()
        value_norm = value.strip()
        if not value_norm:
            continue
        if key_norm == "ssid":
            details["current_network"] = value_norm
        elif key_norm == "bssid":
            details["bssid"] = value_norm
        elif key_norm in {"agrctlrssi", "ctlrssi", "rssi"}:
            details["rssi"] = _safe_int(value_norm)
        elif key_norm in {"agrctlnoise", "noise"}:
            details["noise"] = _safe_int(value_norm)
        elif key_norm == "channel":
            details["channel"] = value_norm
        elif key_norm in {"lasttxrate", "maxrate"}:
            details[key_norm] = _safe_int(value_norm)
        elif key_norm == "security":
            details["security"] = value_norm
        elif key_norm == "state":
            details["state"] = value_norm
    return details


def _scan_connected_with_ipconfig(device: str) -> dict[str, Any]:
    ipconfig = _resolve_command("ipconfig", "ipconfig", "/usr/sbin/ipconfig")
    try:
        raw = _run([ipconfig, "getsummary", device])
    except ValidationError:
        return {}

    details: dict[str, Any] = {"ipconfig_summary_raw": raw}
    for line in raw.splitlines():
        stripped = line.strip()
        if "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key_norm = key.strip().lower()
        value_norm = value.strip().strip("'").strip('"')
        if not value_norm:
            continue
        if key_norm in {"ssid", "wifi_network_name", "network_name"}:
            details["current_network"] = value_norm
        elif key_norm in {"bssid", "wifi_bssid"}:
            details["bssid"] = value_norm
        elif key_norm in {"ip_address", "ip", "ipv4"}:
            details["ip_address"] = value_norm
    return details


def _merge_current_network_payload(base: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in update.items():
        if value in (None, ""):
            continue
        if merged.get(key) in (None, "", "unknown"):
            merged[key] = value
    return merged


def wifi_status() -> JSONResponse:
    _require_macos()
    payload = _current_network_payload()
    message = "Wi-Fi status collected."
    if payload.get("connection_state") == "disconnected":
        message = "Wi-Fi status collected. No active connection found."
    elif payload.get("connection_state") == "unknown":
        message = "Wi-Fi status collected. No Wi-Fi interface was detected."
    return ok(payload, message=message)


def wifi_list() -> JSONResponse:
    _require_macos()
    device, label = _wifi_interface_optional()
    strategy = "airport"
    raw = ""
    networks: list[dict[str, Any]] = []
    sources: dict[str, bool] = {"airport": False, "system_profiler": False, "preferred_networks": False}

    try:
        airport = _resolve_command("airport", str(_AIRPORT_PATH), "airport")
        raw = _run([airport, "-s"])
        networks = _parse_airport_scan(raw)
        sources["airport"] = True
    except ValidationError:
        airport = None

    if not networks:
        try:
            networks = _scan_with_system_profiler()
            strategy = "system_profiler"
            sources["system_profiler"] = True
        except ValidationError:
            networks = []

    preferred_networks: list[dict[str, Any]] = []
    if device:
        try:
            preferred_networks = _scan_with_preferred_networks(device)
            sources["preferred_networks"] = True
        except ValidationError:
            preferred_networks = []
        if not networks and preferred_networks:
            strategy = "preferred_networks"
            networks = [dict(entry) for entry in preferred_networks]

    status = _current_network_payload()
    connected_network = status.get("current_network")
    preferred_ssids = {
        str(item.get("ssid")).strip().lower()
        for item in preferred_networks
        if isinstance(item, dict) and isinstance(item.get("ssid"), str) and str(item.get("ssid")).strip()
    }
    nearby_networks: list[dict[str, Any]] = []
    for entry in networks:
        if not isinstance(entry, dict):
            continue
        ssid = entry.get("ssid")
        if not isinstance(ssid, str) or not ssid.strip():
            continue
        normalized = dict(entry)
        normalized["connected"] = isinstance(connected_network, str) and connected_network.strip() == ssid.strip()
        normalized["saved"] = ssid.strip().lower() in preferred_ssids
        nearby_networks.append(normalized)

    return ok(
        {
            "interface": device,
            "hardware_port": label,
            "count": len(nearby_networks),
            "nearby_count": len(nearby_networks),
            "networks": nearby_networks,
            "nearby_networks": nearby_networks,
            "preferred_networks": preferred_networks,
            "preferred_count": len(preferred_networks),
            "connected_network": connected_network,
            "status": status,
            "strategy": strategy,
            "raw_output": raw,
            "scan_sources": sources,
        },
        message=(
            "Nearby Wi-Fi networks collected."
            if networks
            else "Wi-Fi scan completed, but no nearby networks were returned."
        ),
    )


def wifi_diagnose() -> JSONResponse:
    _require_macos()
    interface_device, interface_label = _wifi_interface_optional()
    current = _current_network_payload()

    command_checks = {
        "airport": _command_exists(str(_AIRPORT_PATH), "airport"),
        "networksetup": _command_exists("networksetup", "/usr/sbin/networksetup"),
        "system_profiler": _command_exists("system_profiler", "/usr/sbin/system_profiler"),
    }

    scan_ready = any(command_checks.values())
    connection_state = current.get("connection_state", "unknown")
    if connection_state == "connected":
        recommendation = "Wi-Fi is connected."
    elif connection_state == "disconnected":
        recommendation = "Wi-Fi is available but not connected."
    else:
        recommendation = "No Wi-Fi interface was detected."

    return ok(
        {
            "platform": sys.platform,
            "interface_detected": interface_device is not None,
            "interface": interface_device,
            "hardware_port": interface_label,
            "current": current,
            "command_checks": command_checks,
            "scan_ready": scan_ready,
            "recommendation": recommendation,
        },
        message="Wi-Fi diagnostics collected.",
    )


def wifi_connect(
    ssid: str = typer.Argument(..., help="Wi-Fi network name to connect to."),
    password: Annotated[str | None, typer.Option("--password", "-p", help="Optional Wi-Fi password.")] = None,
) -> JSONResponse:
    _require_macos()
    networksetup = _resolve_command("networksetup", "networksetup", "/usr/sbin/networksetup")
    device, label = _wifi_interface()
    command = [networksetup, "-setairportnetwork", device, ssid]
    if password:
        command.append(password)
    raw = _run(command)
    status = _current_network_payload()
    return ok(
        {
            "interface": device,
            "hardware_port": label,
            "ssid": ssid,
            "password_supplied": bool(password),
            "raw_output": raw,
            "status": status,
        },
        message=f"Wi-Fi connect request submitted for '{ssid}'.",
    )


def wifi_disconnect() -> JSONResponse:
    _require_macos()
    try:
        airport = _resolve_command("airport", str(_AIRPORT_PATH), "airport")
        raw = _run([airport, "-z"])
    except ValidationError:
        networksetup = _resolve_command("networksetup", "networksetup", "/usr/sbin/networksetup")
        device, _ = _wifi_interface()
        raw = _run([networksetup, "-setairportpower", device, "off"])
    status = _current_network_payload()
    return ok(
        {
            "raw_output": raw,
            "status": status,
        },
        message="Wi-Fi disconnect request submitted.",
    )


def register(registry: CommandRegistry) -> None:
    registry.group("network", help="Network inspection and Wi-Fi control.")
    registry.group("network.wifi", help="Wi-Fi status and control commands.")
    registry.command("status", wifi_status, group="network.wifi", help="Show the current Wi-Fi connection.")
    registry.command("list", wifi_list, group="network.wifi", help="List nearby Wi-Fi networks.")
    registry.command("diagnose", wifi_diagnose, group="network.wifi", help="Diagnose Wi-Fi availability and status.")
    registry.command("connect", wifi_connect, group="network.wifi", help="Connect to a Wi-Fi network.")
    registry.command("disconnect", wifi_disconnect, group="network.wifi", help="Disconnect from Wi-Fi.")
