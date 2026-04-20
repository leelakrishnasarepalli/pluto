from __future__ import annotations

from pluto.core.models import ok
from pluto.devices.commands import _collect_connected_bluetooth, _is_connected_bluetooth_node, _pick_bluetooth_name


def test_connected_bluetooth_predicate_ignores_list_values() -> None:
    node = {
        "connected": ["unexpected", "list"],
        "status": "Connected",
    }

    assert _is_connected_bluetooth_node(node) is True


def test_collect_connected_bluetooth_skips_list_values_without_crashing() -> None:
    payload = {
        "items": [
            {"name": "Keyboard", "connected": ["unexpected", "list"]},
            {"name": "Mouse", "status": "connected", "device_address": "aa:bb:cc:dd:ee:ff"},
        ]
    }

    devices = _collect_connected_bluetooth(payload)

    assert devices == [
        {
            "name": "Mouse",
            "address": "aa:bb:cc:dd:ee:ff",
            "details": {
                "name": "Mouse",
                "status": "connected",
                "device_address": "aa:bb:cc:dd:ee:ff",
            },
        }
    ]


def test_connected_devices_uses_connected_bluetooth_payload(monkeypatch) -> None:
    from pluto import devices as devices_pkg
    from pluto.devices import commands as module

    monkeypatch.setattr(devices_pkg.commands, "_require_macos", lambda: None)
    monkeypatch.setattr(
        devices_pkg.commands,
        "usb_devices",
        lambda: ok({"count": 1, "devices": [{"name": "USB Disk"}], "device_kind": "USB"}),
    )
    monkeypatch.setattr(
        devices_pkg.commands,
        "bluetooth_connected_devices",
        lambda: ok({"count": 2, "devices": [{"name": "Keyboard"}, {"name": "Mouse"}], "device_kind": "connected Bluetooth"}),
    )
    monkeypatch.setattr(
        devices_pkg.commands,
        "bluetooth_devices",
        lambda: ok({"count": 9, "devices": [{"name": "paired"}], "device_kind": "Bluetooth"}),
    )

    data = module.connected_devices().to_dict()["data"]

    assert data["usb"]["count"] == 1
    assert data["bluetooth"]["count"] == 2
    assert data["total"] == 3


def test_pick_bluetooth_name_hides_mac_only_labels() -> None:
    item = {"name": "1C:57:DC:92:2C:30", "address": "1c-57-dc-92-2c-30"}

    assert _pick_bluetooth_name(item) == "Unknown Bluetooth device (1C-57-DC-92-2C-30)"
