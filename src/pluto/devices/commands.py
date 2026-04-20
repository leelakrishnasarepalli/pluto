from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from shutil import which
from typing import Any

from pluto.core.errors import ValidationError
from pluto.core.models import JSONResponse, _serialize, ok
from pluto.core.registry import CommandRegistry

_SYSTEM_PROFILER_CANDIDATES = ("/usr/sbin/system_profiler", "system_profiler")
_BLUEUTIL_CANDIDATES = ("/opt/homebrew/bin/blueutil", "blueutil")
_MAC_ADDRESS_RE = re.compile(r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


def _require_macos() -> None:
    if sys.platform != "darwin":
        raise ValidationError("Device inventory is only available on macOS.")


def _resolve_system_profiler() -> str:
    for candidate in _SYSTEM_PROFILER_CANDIDATES:
        if candidate.startswith("/"):
            if Path(candidate).exists():
                return candidate
        else:
            resolved = which(candidate)
            if resolved:
                return resolved
    raise ValidationError("Required command 'system_profiler' is not available on this system.")


def _run_system_profiler(*sections: str) -> dict[str, Any]:
    command = [_resolve_system_profiler(), "-json", *sections]
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        stdout = (result.stdout or "").strip()
        raise ValidationError(stderr or stdout or "system_profiler failed.")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValidationError("system_profiler output was not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise ValidationError("system_profiler output was not a JSON object.")
    return payload


def _resolve_optional_blueutil() -> str | None:
    for candidate in _BLUEUTIL_CANDIDATES:
        if candidate.startswith("/"):
            if Path(candidate).exists():
                return candidate
        else:
            resolved = which(candidate)
            if resolved:
                return resolved
    return None


def _run_blueutil_listing(listing: str) -> list[dict[str, Any]]:
    blueutil = _resolve_optional_blueutil()
    if blueutil is None:
        return []
    command = [blueutil, f"--{listing}", "--format", "json"]
    try:
        result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=6)
    except (subprocess.SubprocessError, OSError):
        return []
    if result.returncode != 0:
        return []
    try:
        payload = json.loads(result.stdout or "[]")
    except json.JSONDecodeError:
        return []
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return []
    devices: list[dict[str, Any]] = []
    for item in payload:
        if isinstance(item, dict):
            devices.append(item)
    return devices


def _looks_like_mac_address(value: str | None) -> bool:
    if not value or not isinstance(value, str):
        return False
    return _MAC_ADDRESS_RE.fullmatch(value.strip()) is not None


def _pick_bluetooth_name(item: dict[str, Any]) -> str:
    raw_name = _first_string(item, "name", "displayName")
    address = _first_string(item, "address", "id")
    if raw_name and not _looks_like_mac_address(raw_name):
        return raw_name
    if address and not _looks_like_mac_address(address):
        return address
    if address:
        return f"Unknown Bluetooth device ({address.upper()})"
    return "Unknown Bluetooth device"


def _flatten_section(payload: Any, section: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            summary = _summarize_node(node, section)
            if summary is not None:
                items.append(summary)
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    return items


def _collect_connected_bluetooth(payload: Any) -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if _is_connected_bluetooth_node(node):
                name = _first_string(
                    node,
                    "_name",
                    "device_name",
                    "name",
                    "spbluetooth_device_name",
                    "display_name",
                )
                if name:
                    key = name.lower()
                    if key not in seen:
                        seen.add(key)
                        devices.append(
                            {
                                "name": name,
                                "address": _first_string(node, "device_address", "address", "btaddress", "BTAddress"),
                                "details": {
                                    key: _serialize(value)
                                    for key, value in node.items()
                                    if not isinstance(value, (dict, list))
                                },
                            }
                        )
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(payload)
    return devices


def _summarize_node(node: dict[str, Any], section: str) -> dict[str, Any] | None:
    label = _first_string(
        node,
        "_name",
        "device_name",
        "name",
        "spbluetooth_device_name",
        "spusb_product_name",
    )
    if label is None:
        return None

    label_keys = {"_name", "device_name", "name", "spbluetooth_device_name", "spusb_product_name"}
    details = {
        key: _serialize(value)
        for key, value in node.items()
        if key not in label_keys and key != "_items" and not isinstance(value, (dict, list))
    }
    children = node.get("_items", [])
    children_count = len(children) if isinstance(children, list) else 0
    if not details and children_count == 0 and len(node) <= 1:
        return None

    return {
        "name": label,
        "section": section,
        "details": details,
        "children_count": children_count,
    }


def _first_string(node: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _is_connected_bluetooth_node(node: dict[str, Any]) -> bool:
    truthy_keys = (
        "connected",
        "is_connected",
        "device_connected",
        "spbluetooth_device_connected",
        "spbluetooth_connected",
    )
    for key in truthy_keys:
        value = node.get(key)
        if _is_truthy_connection_value(value):
            return True
    status = _first_string(node, "status", "State", "state")
    if isinstance(status, str) and status.lower() in {"connected", "paired", "active"}:
        return True
    return False


def _is_truthy_connection_value(value: Any) -> bool:
    if value is True or value == 1:
        return True
    if isinstance(value, str) and value.strip().lower() in {"yes", "connected"}:
        return True
    return False


def usb_devices() -> JSONResponse:
    _require_macos()
    payload = _run_system_profiler("SPUSBDataType")
    section = payload.get("SPUSBDataType", [])
    devices = _flatten_section(section, "usb")
    names = [
        item.get("name")
        for item in devices[:3]
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]
    summary = f"Found {len(devices)} USB devices."
    if not devices:
        summary = "No USB devices were detected."
    return ok(
        {
            "count": len(devices),
            "devices": devices,
            "raw_sections": list(payload.keys()),
            "device_names": names,
            "device_kind": "USB",
        },
        message=summary,
    )


def bluetooth_devices() -> JSONResponse:
    _require_macos()
    payload = _run_system_profiler("SPBluetoothDataType")
    section = payload.get("SPBluetoothDataType", [])
    devices = _flatten_section(section, "bluetooth")
    source = "system_profiler"
    if not devices:
        paired_devices = _run_blueutil_listing("paired")
        devices = [
            {
                "name": _pick_bluetooth_name(item),
                "section": "bluetooth",
                "details": {key: _serialize(value) for key, value in item.items() if not isinstance(value, (dict, list))},
                "children_count": 0,
            }
            for item in paired_devices
        ]
        if devices:
            source = "blueutil"
    names = [
        item.get("name")
        for item in devices[:3]
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]
    summary = f"Found {len(devices)} Bluetooth devices."
    if not devices:
        summary = "No Bluetooth devices were detected."
    return ok(
        {
            "count": len(devices),
            "devices": devices,
            "raw_sections": list(payload.keys()),
            "device_names": names,
            "device_kind": "Bluetooth",
            "source": source,
        },
        message=summary,
    )


def bluetooth_connected_devices() -> JSONResponse:
    _require_macos()
    payload = _run_system_profiler("SPBluetoothDataType")
    section = payload.get("SPBluetoothDataType", [])
    devices = _collect_connected_bluetooth(section)
    source = "system_profiler"
    if not devices:
        connected_devices = _run_blueutil_listing("connected")
        normalized: list[dict[str, Any]] = []
        for item in connected_devices:
            name = _pick_bluetooth_name(item)
            if not name:
                continue
            normalized.append(
                {
                    "name": name,
                    "address": _first_string(item, "address", "id"),
                    "details": {key: _serialize(value) for key, value in item.items() if not isinstance(value, (dict, list))},
                }
            )
        devices = normalized
        if devices:
            source = "blueutil"
    names = [device.get("name") for device in devices[:3] if isinstance(device.get("name"), str)]
    return ok(
        {
            "count": len(devices),
            "devices": devices,
            "raw_sections": list(payload.keys()),
            "device_names": names,
            "device_kind": "connected Bluetooth",
            "source": source,
        },
        message=(
            f"Found {len(devices)} connected Bluetooth devices."
            if devices
            else "No connected Bluetooth devices were detected."
        ),
    )


def connected_devices() -> JSONResponse:
    _require_macos()
    usb_payload = usb_devices().to_dict()["data"]
    bluetooth_payload = bluetooth_connected_devices().to_dict()["data"]
    return ok(
        {
            "usb": usb_payload,
            "bluetooth": bluetooth_payload,
            "total": usb_payload["count"] + bluetooth_payload["count"],
        },
        message=f"Collected {usb_payload['count'] + bluetooth_payload['count']} connected device records.",
    )


def register(registry: CommandRegistry) -> None:
    registry.group("devices", help="Connected device inventory commands.")
    registry.command("connected", connected_devices, group="devices", help="Summarize connected hardware.")
    registry.command("usb", usb_devices, group="devices", help="List USB devices.")
    registry.command("bluetooth", bluetooth_devices, group="devices", help="List Bluetooth devices.")
    registry.command(
        "bluetooth-connected",
        bluetooth_connected_devices,
        group="devices",
        help="Show connected Bluetooth devices.",
    )
