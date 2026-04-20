from __future__ import annotations

from pluto.network import commands as network_commands


def test_wifi_list_includes_connected_and_saved_flags(monkeypatch) -> None:
    monkeypatch.setattr(network_commands, "_require_macos", lambda: None)
    monkeypatch.setattr(network_commands, "_wifi_interface_optional", lambda: ("en1", "Wi-Fi"))
    monkeypatch.setattr(network_commands, "_resolve_command", lambda *args, **kwargs: "airport")
    monkeypatch.setattr(network_commands, "_run", lambda *_args, **_kwargs: "stub")
    monkeypatch.setattr(
        network_commands,
        "_parse_airport_scan",
        lambda _raw: [
            {"ssid": "Pardhu", "rssi": -45, "channel": "6"},
            {"ssid": "CafeNet", "rssi": -70, "channel": "11"},
        ],
    )
    monkeypatch.setattr(network_commands, "_scan_with_system_profiler", lambda: [])
    monkeypatch.setattr(
        network_commands,
        "_scan_with_preferred_networks",
        lambda _device: [{"ssid": "Pardhu", "source": "preferred"}, {"ssid": "Home"}],
    )
    monkeypatch.setattr(
        network_commands,
        "_current_network_payload",
        lambda: {
            "interface": "en1",
            "hardware_port": "Wi-Fi",
            "current_network": "Pardhu",
            "connection_state": "connected",
            "is_connected": True,
        },
    )

    data = network_commands.wifi_list().to_dict()["data"]

    nearby = data["nearby_networks"]
    assert data["connected_network"] == "Pardhu"
    assert data["preferred_count"] == 2
    assert nearby[0]["ssid"] == "Pardhu"
    assert nearby[0]["connected"] is True
    assert nearby[0]["saved"] is True
    assert nearby[1]["ssid"] == "CafeNet"
    assert nearby[1]["connected"] is False
    assert nearby[1]["saved"] is False


def test_current_network_payload_uses_fallback_sources(monkeypatch) -> None:
    monkeypatch.setattr(network_commands, "_wifi_interface", lambda: ("en1", "Wi-Fi"))
    monkeypatch.setattr(network_commands, "_resolve_command", lambda *args, **kwargs: "networksetup")
    monkeypatch.setattr(network_commands, "_run", lambda *_args, **_kwargs: "You are not associated with an AirPort network.")
    monkeypatch.setattr(
        network_commands,
        "_scan_connected_with_airport",
        lambda: {"current_network": "Pardhu", "bssid": "aa:bb:cc:dd:ee:ff", "rssi": -45},
    )
    monkeypatch.setattr(network_commands, "_scan_connected_with_ipconfig", lambda _device: {"ip_address": "192.168.1.10"})

    data = network_commands._current_network_payload()

    assert data["current_network"] == "Pardhu"
    assert data["connection_state"] == "connected"
    assert data["is_connected"] is True
    assert data["bssid"] == "aa:bb:cc:dd:ee:ff"
    assert data["ip_address"] == "192.168.1.10"
