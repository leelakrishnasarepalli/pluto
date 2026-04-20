from __future__ import annotations

from pathlib import Path

from pluto.core.jsonio import _render_assistant_lines
from pluto.core.models import ok


def test_render_largest_files_honors_requested_limit() -> None:
    files = [
        {"path": Path(f"/tmp/file-{index}.bin"), "size_human": f"{10 - index}.0GB", "size_bytes": (10 - index) * 1024}
        for index in range(10)
    ]
    response = ok(
        {
            "path": Path("/tmp"),
            "count": 10,
            "limit": 10,
            "files": files,
            "excluded_count": 0,
        },
        message="Found 10 largest files under /tmp.",
    )

    lines = _render_assistant_lines(response)

    top_lines = [line for line in lines if line.startswith("- /tmp/file-")]
    assert len(top_lines) == 10


def test_render_executed_steps_keeps_bluetooth_details_visible() -> None:
    response = ok(
        {
            "answer": "I ran devices.connected.",
            "executed_steps": [
                {
                    "command": "devices.connected",
                    "status": "ok",
                    "result": {
                        "data": {
                            "usb": {"count": 0, "device_kind": "USB"},
                            "bluetooth": {"count": 1, "device_kind": "connected Bluetooth"},
                            "total": 1,
                        }
                    },
                }
            ],
        },
        message="ok",
    )

    lines = _render_assistant_lines(response)

    assert "  bluetooth:" in lines
    assert "    count: 1" in lines


def test_render_connected_devices_shows_names() -> None:
    response = ok(
        {
            "usb": {"count": 0, "devices": []},
            "bluetooth": {
                "count": 2,
                "devices": [
                    {"name": "AirPods"},
                    {"name": "Unknown Bluetooth device (1C-57-DC-92-2C-30)"},
                ],
            },
            "total": 2,
        },
        message="Collected 2 connected device records.",
    )

    lines = _render_assistant_lines(response)

    assert "connected_bluetooth_devices:" in lines
    assert "- AirPods" in lines


def test_render_wifi_list_shows_nearby_and_saved_networks() -> None:
    response = ok(
        {
            "interface": "en1",
            "hardware_port": "Wi-Fi",
            "nearby_count": 2,
            "preferred_count": 2,
            "connected_network": "Pardhu",
            "nearby_networks": [
                {"ssid": "Pardhu", "connected": True, "saved": True, "rssi": -41, "channel": "6"},
                {"ssid": "CafeNet", "connected": False, "saved": False, "rssi": -72, "channel": "11"},
            ],
            "preferred_networks": [{"ssid": "Pardhu"}, {"ssid": "Home"}],
        },
        message="Nearby Wi-Fi networks collected.",
    )

    lines = _render_assistant_lines(response)

    assert "nearby_networks:" in lines
    assert "- Pardhu | connected | saved | rssi -41 | ch 6" in lines
    assert "- CafeNet | rssi -72 | ch 11" in lines
    assert "saved_networks:" in lines
    assert "- Home" in lines


def test_render_wifi_status_shows_connection_details() -> None:
    response = ok(
        {
            "interface": "en1",
            "hardware_port": "Wi-Fi",
            "connection_state": "connected",
            "is_connected": True,
            "current_network": "Pardhu",
            "bssid": "aa:bb:cc:dd:ee:ff",
            "rssi": -44,
            "channel": "149",
            "ip_address": "192.168.1.10",
        },
        message="Wi-Fi status collected.",
    )

    lines = _render_assistant_lines(response)

    assert "current_network: Pardhu" in lines
    assert "bssid: aa:bb:cc:dd:ee:ff" in lines
    assert "ip_address: 192.168.1.10" in lines
