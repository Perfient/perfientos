"""
Unit tests for PerfientOS device networking, host interface detection, and hotspot onboarding.
"""
import os
import re
import shutil
import sys
import threading
import time
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

REPO_ROOT = Path(__file__).resolve().parent.parent

import server  # noqa: E402, F401
from routers import device  # noqa: E402


def test_is_virtual_interface_filters_virtual_and_accepts_physical(tmp_path, monkeypatch):
    for virt in ("lo", "docker0", "br-abcdef1234", "veth1a2b3c", "tailscale0", "wg0"):
        assert device._is_virtual_interface(virt) is True

    # Mock sysfs tree: <tmp_path>/sys/class/net and <tmp_path>/sys/devices/virtual/net/eth0
    net_dir = tmp_path / "sys" / "class" / "net"
    (net_dir / "eth0").mkdir(parents=True)
    (net_dir / "enp2s0").mkdir(parents=True)
    (net_dir / "wlp4s0").mkdir(parents=True)
    (tmp_path / "sys" / "devices" / "virtual" / "net" / "eth0").mkdir(parents=True)

    # Docker container virtual eth0 detected via sibling devices/virtual/net/eth0
    assert device._is_virtual_interface("eth0", str(net_dir)) is True
    # Physical NICs remain accepted
    assert device._is_virtual_interface("enp2s0", str(net_dir)) is False
    assert device._is_virtual_interface("wlp4s0", str(net_dir)) is False

    # Also verify symlink resolution branch (/devices/virtual/net/<ifname>)
    real_islink = os.path.islink
    real_realpath = os.path.realpath

    def fake_islink(p):
        if os.path.basename(p) == "veth_custom":
            return True
        return real_islink(p)

    def fake_realpath(p):
        if os.path.basename(p) == "veth_custom":
            return "/sys/devices/virtual/net/veth_custom"
        return real_realpath(p)

    monkeypatch.setattr(os.path, "islink", fake_islink)
    monkeypatch.setattr(os.path, "realpath", fake_realpath)
    assert device._is_virtual_interface("veth_custom", str(net_dir)) is True


def test_host_sys_net_and_route_do_not_fallback_inside_isolated_netns(monkeypatch):
    monkeypatch.setattr(device, "_is_in_isolated_container_netns", lambda: True)

    checked_dirs = []
    checked_files = []

    def fake_isdir(path):
        checked_dirs.append(path)
        # Simulate only container-local /sys/class/net existing (no host mounts present)
        return path == "/sys/class/net"

    def fake_isfile(path):
        checked_files.append(path)
        return path == "/proc/1/net/route"

    monkeypatch.setattr(os.path, "isdir", fake_isdir)
    monkeypatch.setattr(os.path, "isfile", fake_isfile)

    assert device._get_host_sys_net_dir() is None
    assert "/sys/class/net" not in checked_dirs

    assert device._get_host_route_file() is None
    assert "/proc/1/net/route" not in checked_files


def test_has_ethernet_carrier_ignores_virtual_and_checks_physical_only(tmp_path, monkeypatch):
    net_dir = tmp_path / "sys" / "class" / "net"
    (tmp_path / "sys" / "devices" / "virtual" / "net" / "eth0").mkdir(parents=True)

    # Virtual eth0 with carrier=1 + unplugged physical Ethernet + connected Wi-Fi
    (net_dir / "eth0").mkdir(parents=True)
    (net_dir / "eth0" / "carrier").write_text("1", encoding="utf-8")

    (net_dir / "tailscale0").mkdir(parents=True)
    (net_dir / "tailscale0" / "carrier").write_text("1", encoding="utf-8")

    (net_dir / "enp2s0").mkdir(parents=True)
    (net_dir / "enp2s0" / "carrier").write_text("0", encoding="utf-8")

    (net_dir / "wlp4s0" / "wireless").mkdir(parents=True)
    (net_dir / "wlp4s0" / "carrier").write_text("1", encoding="utf-8")

    monkeypatch.setattr(device, "_get_host_sys_net_dir", lambda: str(net_dir))
    assert device._has_ethernet_carrier() is False

    # Plug cable into physical Ethernet enp2s0
    (net_dir / "enp2s0" / "carrier").write_text("1", encoding="utf-8")
    assert device._has_ethernet_carrier() is True


def test_ensure_hotspot_tools_skips_apt_when_offline(monkeypatch):
    monkeypatch.setattr(device, "_HOTSPOT_TOOLS_INSTALLED", False)
    monkeypatch.setattr(device, "_has_hostapd_binary", lambda: False)
    monkeypatch.setattr(device, "_has_dnsmasq_binary", lambda: False)
    monkeypatch.setattr(device, "_is_network_connected", lambda: False)

    host_cmds = []
    monkeypatch.setattr(device, "_run_host_cmd", lambda cmd, timeout=10: host_cmds.append(cmd) or (1, "", ""))

    device._ensure_hotspot_tools()

    assert host_cmds == []
    assert device._HOTSPOT_TOOLS_INSTALLED is False


def test_kill_wireless_daemons_uses_synchronous_systemd_run_wait(monkeypatch):
    host_cmds = []
    monkeypatch.setattr(device, "_run_host_cmd", lambda cmd, timeout=10: host_cmds.append(cmd) or (0, "", ""))
    monkeypatch.setattr(device.time, "sleep", lambda _s: None)
    monkeypatch.setattr(os.path, "isdir", lambda _p: False)
    monkeypatch.setattr(shutil, "which", lambda _b: None)

    device._kill_wireless_daemons(iface="wlp4s0", kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)

    systemd_cmds = [c for c in host_cmds if "systemd-run" in c]
    assert len(systemd_cmds) == 1
    assert "--wait" in systemd_cmds[0]
    assert "--collect" in systemd_cmds[0]


def test_start_dhcp_server_falls_back_to_container_dnsmasq_via_netns(monkeypatch):
    netns_cmds = []

    monkeypatch.setattr(device, "_kill_wireless_daemons", lambda **kwargs: None)
    monkeypatch.setattr(device, "_has_dnsmasq_binary", lambda: False)
    monkeypatch.setattr(shutil, "which", lambda b: "/usr/sbin/dnsmasq" if b == "dnsmasq" else None)

    real_exists = os.path.exists
    monkeypatch.setattr(os.path, "exists", lambda p: True if p == "/host-proc/1/ns/net" else real_exists(p))

    def fake_netns_cmd(cmd_args, timeout=3):
        netns_cmds.append(list(cmd_args))
        # Fail captive port 53 bind first, succeed on --port=0 DHCP-only fallback
        if cmd_args[0] == "dnsmasq" and "--port=0" not in cmd_args:
            return 2, "", "dnsmasq: failed to create listening socket for 192.168.8.1: Address already in use"
        return 0, "", ""

    monkeypatch.setattr(device, "_run_netns_cmd", fake_netns_cmd)

    device._start_dhcp_server("wlp4s0")

    dnsmasq_calls = [c for c in netns_cmds if c and c[0] == "dnsmasq"]
    assert len(dnsmasq_calls) == 2
    assert "--user=root" in dnsmasq_calls[0]
    assert "--address=/#/192.168.8.1" in dnsmasq_calls[0]
    assert "--user=root" in dnsmasq_calls[1]
    assert "--port=0" in dnsmasq_calls[1]


def test_is_network_connected_ignores_link_local_ipv4(tmp_path, monkeypatch):
    net_dir = tmp_path / "sys" / "class" / "net"
    (net_dir / "wlp4s0" / "wireless").mkdir(parents=True)
    (net_dir / "wlp4s0" / "carrier").write_text("1", encoding="utf-8")
    (net_dir / "wlp4s0" / "operstate").write_text("up", encoding="utf-8")

    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    monkeypatch.setattr(device, "HOTSPOT_ACTIVE", False)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", "wlp4s0")
    monkeypatch.setattr(device, "_find_wifi_interface", lambda: "wlp4s0")
    monkeypatch.setattr(device, "_get_host_sys_net_dir", lambda: str(net_dir))
    monkeypatch.setattr(device, "_get_host_route_file", lambda: None)

    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=2: (0, "3: wlp4s0: inet 169.254.12.34/16 scope link wlp4s0\n", ""),
    )
    assert device._is_network_connected(is_ap_active=False) is False

    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=2: (0, "3: wlp4s0: inet 192.168.1.55/24 brd 192.168.1.255 scope global wlp4s0\n", ""),
    )
    assert device._is_network_connected(is_ap_active=False) is True


def test_start_hotspot_ap_attempt2_containerized_hostapd_promoted_before_host_wpa(monkeypatch):
    # Preserve module state across test
    monkeypatch.setattr(device, "HOTSPOT_ACTIVE", False)
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", False)
    monkeypatch.setattr(device, "HOTSPOT_SSID", None)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", None)
    monkeypatch.setattr(device, "_LAST_HOTSPOT_ERROR", "previous error")
    monkeypatch.setattr(device, "_CACHED_WIFI_SCAN_RESULTS", [{"ssid": "Neighbor"}])

    monkeypatch.setattr(device, "_find_wifi_interface", lambda: "wlp4s0")
    monkeypatch.setattr(device, "_get_hotspot_ssid", lambda: "Perfient_Setup_BOX1")
    monkeypatch.setattr(device, "_ensure_hotspot_tools", lambda: None)
    monkeypatch.setattr(device, "_has_hostapd_binary", lambda: False)
    monkeypatch.setattr(device, "_kill_wireless_daemons", lambda **kwargs: None)
    monkeypatch.setattr(device, "_get_core_docker_image", lambda: "perfient-core-os:local")
    monkeypatch.setattr(device, "_is_hotspot_broadcasting", lambda iface=None: False)
    monkeypatch.setattr(device, "_run_netns_cmd", lambda cmd_args, timeout=2: (1, "", ""))
    monkeypatch.setattr(device.time, "sleep", lambda _s: None)

    host_cmds = []

    def fake_run_host_cmd(cmd, timeout=10):
        host_cmds.append(cmd)
        # Even if host has wpa_supplicant installed, Attempt 2 containerized AP must run first!
        if cmd == "which wpa_supplicant":
            return 0, "/sbin/wpa_supplicant", ""
        return 0, "", ""

    monkeypatch.setattr(device, "_run_host_cmd", fake_run_host_cmd)

    real_exists = os.path.exists
    monkeypatch.setattr(os.path, "exists", lambda p: True if p == "/var/run/docker.sock" else real_exists(p))

    mock_container = MagicMock()
    mock_container.status = "running"
    mock_container.logs.return_value = b"wlp4s0: AP-ENABLED\n"

    mock_client = MagicMock()
    mock_client.containers.get.side_effect = Exception("not found")
    mock_client.containers.run.return_value = mock_container

    fake_docker = types.SimpleNamespace(from_env=MagicMock(return_value=mock_client))
    monkeypatch.setitem(sys.modules, "docker", fake_docker)

    ok, err = device._start_hotspot_ap(force=True, manual=True)

    assert ok is True
    assert err == ""
    assert device.HOTSPOT_ACTIVE is True
    assert device.HOTSPOT_SSID == "Perfient_Setup_BOX1"
    assert device._LAST_HOTSPOT_ERROR == ""
    # Confirm Attempt 3 (host wpa_supplicant AP) was NOT even reached
    assert "which wpa_supplicant" not in host_cmds

    mock_client.containers.run.assert_called_once()
    call_args, call_kwargs = mock_client.containers.run.call_args
    assert call_args[0] == "perfient-core-os:local"
    assert call_kwargs["name"] == "perfient_setup_hostapd"
    assert call_kwargs["network_mode"] == "host"
    assert call_kwargs["pid_mode"] == "host"
    assert call_kwargs["privileged"] is True
    assert "volumes" not in call_kwargs

    cmd_list = call_kwargs["command"]
    assert cmd_list[:2] == ["sh", "-c"]
    script = cmd_list[2]
    assert "chroot /host-root" not in script
    assert "/tmp/perfient_hostapd.conf" in script
    assert "/tmp/perfient_hostapd_minimal.conf" in script
    assert "/tmp/perfient_wpa_ap.conf" in script
    assert "ssid=Perfient_Setup_BOX1" in script
    assert "--user=root" in script
    assert "--address=/#/192.168.8.1" in script
    assert "--port=0" in script
    assert "ip addr replace 192.168.8.1/24" in script


@pytest.mark.parametrize("backing_source", ["perfient_wpa_sta", "netplan"])
def test_manual_hotspot_while_on_wifi_schedules_5min_limit_and_restores_previous_wifi(
    tmp_path, monkeypatch, backing_source
):
    host_root = tmp_path / "host"
    (host_root / "etc").mkdir(parents=True)
    (host_root / "tmp").mkdir(parents=True)
    (host_root / "run" / "netplan").mkdir(parents=True)

    if backing_source == "netplan":
        (host_root / "run" / "netplan" / "wpa-wlp4s0.conf").write_text('network={\n  ssid="OfficeNet"\n}\n', encoding="utf-8")
    else:
        (host_root / "etc" / "perfient_wpa_sta.conf").write_text('network={\n  ssid="OfficeNet"\n}\n', encoding="utf-8")

    monkeypatch.setattr(device, "HOST_ROOT", str(host_root))
    monkeypatch.setattr(device, "HOTSPOT_ACTIVE", False)
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", False)
    monkeypatch.setattr(device, "HOTSPOT_SSID", None)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", "wlp4s0")
    monkeypatch.setattr(device, "HOTSPOT_MANUAL_EXPIRES_AT", 0.0)
    monkeypatch.setattr(device, "_HOTSPOT_PREVIOUS_WIFI", None)
    monkeypatch.setattr(device, "_HOTSPOT_FALLBACK_TIMER", None)
    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    monkeypatch.setattr(device, "_find_wifi_interface", lambda: "wlp4s0")
    monkeypatch.setattr(device, "_get_hotspot_ssid", lambda: "Perfient_Setup_BOX1")
    monkeypatch.setattr(device, "_has_ethernet_carrier", lambda: False)
    monkeypatch.setattr(device, "_is_hotspot_broadcasting", lambda iface=None: False)
    monkeypatch.setattr(device, "_kill_wireless_daemons", lambda **kwargs: None)
    monkeypatch.setattr(device, "_announce_mdns_identity", lambda: None)
    monkeypatch.setattr(device.time, "sleep", lambda _s: None)

    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=3: (0, "Connected to aa:bb:cc\n\tSSID: OfficeNet\n", "") if cmd_args[:2] == ["iw", "dev"] else (0, "", ""),
    )

    host_cmds = []

    def fake_host_cmd(cmd, timeout=10):
        cmd_s = cmd if isinstance(cmd, str) else " ".join(cmd)
        host_cmds.append(cmd_s)
        if "wpa_cli" in cmd_s and "status" in cmd_s:
            return 1, "", ""
        return 0, "", ""

    monkeypatch.setattr(device, "_run_host_cmd", fake_host_cmd)

    # Capture timer without actually sleeping 300s and run deferred AP thread inline cleanly
    created_timers = []

    class FakeTimer:
        def __init__(self, interval, fn):
            self.interval = interval
            self.fn = fn
            self.daemon = False
            self.cancelled = False
            self.started = False
            created_timers.append(self)

        def start(self):
            self.started = True

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(device.threading, "Timer", FakeTimer)

    started_threads = []
    real_thread = threading.Thread

    class InlineThread:
        def __init__(self, target=None, daemon=False, **kwargs):
            self._target = target

        def start(self):
            started_threads.append(self._target)
            device.HOTSPOT_ACTIVE = True

    monkeypatch.setattr(device.threading, "Thread", InlineThread)
    monkeypatch.setattr(device, "_start_hotspot_ap", lambda force=True, manual=True: (True, ""))

    try:
        res = device.start_hotspot_endpoint(user="admin")
        assert res["status"] == "started"
        assert res["timeout_seconds"] == 300
        assert res["fallback_ssid"] == "OfficeNet"
        assert len(created_timers) == 1
        assert created_timers[0].interval == 300.0
        assert created_timers[0].started is True
        assert device._HOTSPOT_PREVIOUS_WIFI["source"] == backing_source

        # Verify _get_network_info exposes countdown + fallback SSID while broadcasting
        monkeypatch.setattr(device, "_is_hotspot_broadcasting", lambda iface=None: True)
        monkeypatch.setattr(device, "_get_host_sys_net_dir", lambda: None)
        monkeypatch.setattr(device, "_get_host_leases_and_ips", lambda: [])
        monkeypatch.setattr(device, "_get_host_route_file", lambda: None)
        monkeypatch.setattr(device, "_get_host_wifi_profiles", lambda: [])
        monkeypatch.setattr(device, "_get_host_netplan_wifis", lambda: [])
        info = device._get_network_info()
        assert info["hotspot_remaining_seconds"] is not None
        assert 200 <= info["hotspot_remaining_seconds"] <= 300
        assert info["hotspot_fallback_ssid"] == "OfficeNet"

        # Simulate 5-minute expiry firing
        host_cmds.clear()
        monkeypatch.setattr(device, "HOTSPOT_MANUAL_EXPIRES_AT", time.time() - 5.0)
        device._on_manual_hotspot_timeout()

        assert device.HOTSPOT_ACTIVE is False
        assert device.HOTSPOT_MANUAL is False
        assert device._HOTSPOT_PREVIOUS_WIFI is None
        assert device.HOTSPOT_MANUAL_EXPIRES_AT == 0.0
        assert created_timers[0].cancelled is True

        joined_cmds = "\n".join(host_cmds)
        if backing_source == "netplan":
            assert "systemctl start netplan-wpa-wlp4s0.service" in joined_cmds
            assert (host_root / "tmp" / "perfient_prev_wpa_sta.conf").is_file()
            assert "/tmp/perfient_prev_wpa_sta.conf" in joined_cmds
        else:
            assert "/etc/perfient_wpa_sta.conf" in joined_cmds
        assert "networkctl reconfigure wlp4s0" in joined_cmds
    finally:
        device._cancel_manual_hotspot_timer()
        monkeypatch.setattr(device.threading, "Thread", real_thread)


def test_manual_hotspot_failure_restores_previous_wifi_and_preserves_error(monkeypatch):
    monkeypatch.setattr(device, "HOTSPOT_ACTIVE", False)
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", False)
    monkeypatch.setattr(device, "HOTSPOT_SSID", None)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", "wlp4s0")
    monkeypatch.setattr(device, "HOTSPOT_MANUAL_EXPIRES_AT", 0.0)
    monkeypatch.setattr(device, "_HOTSPOT_PREVIOUS_WIFI", None)
    monkeypatch.setattr(device, "_HOTSPOT_FALLBACK_TIMER", None)
    monkeypatch.setattr(device, "_LAST_HOTSPOT_ERROR", "")
    monkeypatch.setattr(device, "_find_wifi_interface", lambda: "wlp4s0")
    monkeypatch.setattr(device, "_get_hotspot_ssid", lambda: "Perfient_Setup_BOX1")
    monkeypatch.setattr(device, "_has_ethernet_carrier", lambda: True)
    monkeypatch.setattr(device, "_is_hotspot_broadcasting", lambda iface=None: False)
    monkeypatch.setattr(device, "_snapshot_previous_wifi", lambda: {"ssid": "HomeWiFi", "iface": "wlp4s0", "source": "perfient_wpa_sta"})

    restored_calls = []
    monkeypatch.setattr(
        device,
        "_stop_hotspot_ap",
        lambda restore_sta=False, previous_wifi=None: restored_calls.append((restore_sta, previous_wifi)) or True,
    )

    def failing_start(force=False, manual=False):
        device._LAST_HOTSPOT_ERROR = "driver does not support AP mode"
        return False, "driver does not support AP mode"

    monkeypatch.setattr(device, "_start_hotspot_ap", failing_start)

    try:
        with pytest.raises(HTTPException) as exc_info:
            device.start_hotspot_endpoint(user="admin")
        assert exc_info.value.status_code == 500
        assert "driver does not support AP mode" in exc_info.value.detail
        assert device._LAST_HOTSPOT_ERROR == "driver does not support AP mode"
        assert len(restored_calls) == 1
        assert restored_calls[0][0] is True
        assert restored_calls[0][1]["ssid"] == "HomeWiFi"
    finally:
        device._cancel_manual_hotspot_timer()


def test_hotspot_connect_and_stop_cancel_fallback_timer(monkeypatch):
    fake_timer = MagicMock()
    monkeypatch.setattr(device, "_LAST_CAPTIVE_ACTIVITY_AT", 0.0)
    monkeypatch.setattr(device, "_HOTSPOT_FALLBACK_TIMER", fake_timer)
    monkeypatch.setattr(device, "HOTSPOT_MANUAL_EXPIRES_AT", time.time() + 250.0)
    monkeypatch.setattr(device, "_HOTSPOT_PREVIOUS_WIFI", {"ssid": "OldWiFi", "iface": "wlp4s0", "source": "wpa_sta"})
    monkeypatch.setattr(device, "_stop_hotspot_ap", lambda restore_sta=False, previous_wifi=None: True)

    class NoopThread:
        def __init__(self, target=None, daemon=False):
            pass

        def start(self):
            pass

    monkeypatch.setattr(device.threading, "Thread", NoopThread)

    try:
        res_conn = device.hotspot_connect_wifi(device.NetworkConnectRequest(ssid="NewWiFi", password="secret"))
        assert res_conn["status"] == "connected"
        fake_timer.cancel.assert_called_once()
        assert device.HOTSPOT_MANUAL_EXPIRES_AT == 0.0
        assert device._HOTSPOT_PREVIOUS_WIFI is None

        fake_timer2 = MagicMock()
        monkeypatch.setattr(device, "_HOTSPOT_FALLBACK_TIMER", fake_timer2)
        monkeypatch.setattr(device, "HOTSPOT_MANUAL_EXPIRES_AT", time.time() + 250.0)
        monkeypatch.setattr(device, "_HOTSPOT_PREVIOUS_WIFI", {"ssid": "OldWiFi", "iface": "wlp4s0", "source": "wpa_sta"})
        res_stop = device.stop_hotspot_endpoint(user="admin")
        assert res_stop["status"] == "stopped"
        fake_timer2.cancel.assert_called_once()
        assert device.HOTSPOT_MANUAL_EXPIRES_AT == 0.0
        assert device._HOTSPOT_PREVIOUS_WIFI is None
    finally:
        device._cancel_manual_hotspot_timer()


def test_docker_compose_and_dockerfile_boot_hotspot_readiness():
    compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "perfient-web-gateway:\n        condition: service_started" in compose_text
    assert "perfient-searxng:\n        condition: service_started" in compose_text

    gaia_compose = (REPO_ROOT / "data" / "agents" / "gaia" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "dockerfile: Dockerfile" in gaia_compose

    appliance_text = (REPO_ROOT / "docker-compose.appliance.yml").read_text(encoding="utf-8")
    assert "ENABLE_APPLIANCE_WATCHDOGS=${ENABLE_APPLIANCE_WATCHDOGS:-1}" in appliance_text

    dockerfile_text = (REPO_ROOT / "deployment" / "docker" / "core.Dockerfile").read_text(encoding="utf-8")
    assert "procps" in dockerfile_text


def test_frontend_network_placeholders_and_static_hotspot_binding():
    html_text = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert '<strong id="device-net-type">Checking…</strong>' in html_text
    assert '<strong id="device-net-type">Ethernet (LAN)</strong>' not in html_text
    assert '<span id="device-net-interface" style="font-family: monospace;">--</span>' in html_text
    assert re.search(r'<span id="device-net-interface"[^>]*>eth0</span>', html_text) is None

    settings_js = (REPO_ROOT / "frontend" / "js" / "settings.js").read_text(encoding="utf-8")
    assert "device-hotspot-toggle-btn" in settings_js
    assert "hotspot_remaining_seconds" in settings_js
    assert re.search(r"hotspotToggleBtnInit\s*\.addEventListener\(\s*'click'", settings_js) is not None
    assert "hotspotToggleBtn.onclick" not in settings_js


def test_has_working_ethernet_requires_ip_or_default_route(tmp_path, monkeypatch):
    net_dir = tmp_path / "sys" / "class" / "net"
    (net_dir / "enp2s0").mkdir(parents=True)
    (net_dir / "enp2s0" / "carrier").write_text("1", encoding="utf-8")

    monkeypatch.setattr(device, "_get_host_sys_net_dir", lambda: str(net_dir))
    monkeypatch.setattr(device, "_get_default_route_ifaces", lambda: {})
    monkeypatch.setattr(device, "_get_iface_ipv4_addrs", lambda _iface: [])

    # Carrier-only dead link must return False
    assert device._has_working_ethernet() is False

    # Adding a valid IPv4 makes Ethernet working
    monkeypatch.setattr(device, "_get_iface_ipv4_addrs", lambda iface: ["10.0.0.50"] if iface == "enp2s0" else [])
    assert device._has_working_ethernet() is True

    # Or having a default route even before IP cache returns True
    monkeypatch.setattr(device, "_get_iface_ipv4_addrs", lambda _iface: [])
    monkeypatch.setattr(device, "_get_default_route_ifaces", lambda: {"enp2s0": "10.0.0.1"})
    assert device._has_working_ethernet() is True


def test_get_network_info_prioritizes_ethernet_when_both_ethernet_and_wifi_connected(tmp_path, monkeypatch):
    net_dir = tmp_path / "sys" / "class" / "net"
    (net_dir / "enp2s0").mkdir(parents=True)
    (net_dir / "enp2s0" / "operstate").write_text("up", encoding="utf-8")
    (net_dir / "enp2s0" / "carrier").write_text("1", encoding="utf-8")
    (net_dir / "enp2s0" / "address").write_text("aa:bb:cc:dd:ee:01", encoding="utf-8")
    (net_dir / "enp2s0" / "speed").write_text("1000", encoding="utf-8")

    (net_dir / "wlp4s0" / "wireless").mkdir(parents=True)
    (net_dir / "wlp4s0" / "operstate").write_text("up", encoding="utf-8")
    (net_dir / "wlp4s0" / "carrier").write_text("1", encoding="utf-8")
    (net_dir / "wlp4s0" / "address").write_text("aa:bb:cc:dd:ee:02", encoding="utf-8")

    # Route table has default routes on BOTH interfaces (enp2s0 Ethernet + wlp4s0 Wi-Fi)
    route_file = tmp_path / "route"
    route_file.write_text(
        "Iface\tDestination\tGateway\tFlags\n"
        "enp2s0\t00000000\t0101A8C0\t0003\n"
        "wlp4s0\t00000000\t0102A8C0\t0003\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    monkeypatch.setattr(device, "HOTSPOT_ACTIVE", False)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", "wlp4s0")
    monkeypatch.setattr(device, "_LAST_HOTSPOT_ERROR", "")
    monkeypatch.setattr(device, "_get_host_sys_net_dir", lambda: str(net_dir))
    monkeypatch.setattr(device, "_get_host_route_file", lambda: str(route_file))
    monkeypatch.setattr(device, "_find_wifi_interface", lambda: "wlp4s0")
    monkeypatch.setattr(device, "_is_hotspot_broadcasting", lambda iface=None: False)
    monkeypatch.setattr(device, "_get_host_wifi_profiles", lambda: [])
    monkeypatch.setattr(device, "_get_host_netplan_wifis", lambda: [])
    monkeypatch.setattr(device, "_get_host_leases_and_ips", lambda: [])

    def fake_netns_cmd(cmd_args, timeout=3):
        if cmd_args[:2] == ["iw", "dev"]:
            return 0, "Connected to 11:22:33\n\tSSID: HomeWiFi\n", ""
        if cmd_args[:4] == ["ip", "-4", "addr", "show"]:
            dev = cmd_args[-1]
            if dev == "enp2s0":
                return 0, "2: enp2s0: inet 192.168.1.25/24 brd 192.168.1.255 scope global enp2s0\n", ""
            if dev == "wlp4s0":
                return 0, "3: wlp4s0: inet 192.168.2.99/24 brd 192.168.2.255 scope global wlp4s0\n", ""
        return 1, "", ""

    monkeypatch.setattr(device, "_run_netns_cmd", fake_netns_cmd)

    info = device._get_network_info()
    assert info["status"] == "online"
    assert info["connection_type"] == "Ethernet (LAN)"
    assert info["interface"] == "enp2s0"
    assert info["ip_address"] == "192.168.1.25"
    assert info["gateway"] == "192.168.1.1"
    assert info["mac_address"] == "aa:bb:cc:dd:ee:01"
    assert info["connected_ssid"] == "HomeWiFi"


def test_probe_switches_to_ethernet_immediately_during_auto_hotspot(monkeypatch):
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", False)
    monkeypatch.setattr(device, "_WIFI_CONNECTING_UNTIL", 0.0)
    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    monkeypatch.setattr(device, "_LAST_CAPTIVE_ACTIVITY_AT", 0.0)
    monkeypatch.setattr(device, "_has_working_ethernet", lambda: True)

    stopped = []
    announced = []
    monkeypatch.setattr(device, "_stop_hotspot_ap", lambda restore_sta=False, previous_wifi=None: stopped.append(restore_sta) or True)
    monkeypatch.setattr(device, "_announce_mdns_identity", lambda: announced.append(True))

    assert device._probe_saved_wifi_while_hotspot_active() is True
    assert stopped == [False]
    assert announced == [True]


def test_probe_uses_non_disruptive_ap_force_scan_and_reconnects_or_restores_hotspot(monkeypatch):
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", False)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", "wlp4s0")
    monkeypatch.setattr(device, "_WIFI_CONNECTING_UNTIL", 0.0)
    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    monkeypatch.setattr(device, "_LAST_CAPTIVE_ACTIVITY_AT", 0.0)
    monkeypatch.setattr(device, "_has_working_ethernet", lambda: False)
    monkeypatch.setattr(device, "_get_saved_wifi_ssids", lambda iface=None: ["SavedNet"])
    monkeypatch.setattr(device, "_has_saved_wifi_config", lambda iface=None: True)

    stopped = []
    started = []
    monkeypatch.setattr(device, "_stop_hotspot_ap", lambda restore_sta=False, previous_wifi=None: stopped.append(restore_sta) or True)
    monkeypatch.setattr(device, "_start_hotspot_ap", lambda force=False, manual=False: started.append(force) or (True, ""))

    # Case 1: ap-force scan succeeds, SavedNet is NOT present -> zero disruption
    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=6: (0, "BSS aa:bb:cc:dd:ee:ff(on wlp4s0)\n\tSSID: NeighborWiFi\n", ""),
    )
    assert device._probe_saved_wifi_while_hotspot_active() is False
    assert stopped == []

    # Case 2: ap-force finds SavedNet and reconnect succeeds -> switches to Wi-Fi
    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=6: (0, "BSS aa:bb:cc:dd:ee:ff(on wlp4s0)\n\tSSID: SavedNet\n", ""),
    )
    monkeypatch.setattr(device, "_try_reconnect_saved_wifi", lambda iface=None, wait_seconds=15.0, scan_first=False: True)
    assert device._probe_saved_wifi_while_hotspot_active() is True
    assert stopped == [False]
    assert started == []
    assert device._HOTSPOT_TRANSITION_UNTIL == 0.0

    # Case 3: ap-force finds SavedNet, reconnect fails -> re-activates Hotspot
    stopped.clear()
    monkeypatch.setattr(device, "_try_reconnect_saved_wifi", lambda iface=None, wait_seconds=15.0, scan_first=False: False)
    assert device._probe_saved_wifi_while_hotspot_active() is False
    assert stopped == [False]
    assert started == [True]
    assert device._HOTSPOT_TRANSITION_UNTIL == 0.0


def test_probe_fallback_without_ap_force_respects_clients_and_activity_and_reconnects_when_idle(monkeypatch):
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", False)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", "wlp4s0")
    monkeypatch.setattr(device, "_WIFI_CONNECTING_UNTIL", 0.0)
    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    monkeypatch.setattr(device, "_has_working_ethernet", lambda: False)
    monkeypatch.setattr(device, "_get_saved_wifi_ssids", lambda iface=None: ["SavedNet"])
    monkeypatch.setattr(device, "_has_saved_wifi_config", lambda iface=None: True)

    stopped = []
    started = []
    monkeypatch.setattr(device, "_stop_hotspot_ap", lambda restore_sta=False, previous_wifi=None: stopped.append(restore_sta) or True)
    monkeypatch.setattr(device, "_start_hotspot_ap", lambda force=False, manual=False: started.append(force) or (True, ""))

    # Scan ap-force unsupported
    def netns_no_ap_force(cmd_args, timeout=6):
        if "ap-force" in cmd_args:
            return 1, "", "command failed: Operation not supported (-95)"
        if "dump" in cmd_args:
            return 0, "Station aa:bb:cc:dd:ee:01 (on wlp4s0)\n", ""
        return 1, "", ""

    monkeypatch.setattr(device, "_LAST_CAPTIVE_ACTIVITY_AT", 0.0)
    monkeypatch.setattr(device, "_run_netns_cmd", netns_no_ap_force)
    # Must NOT drop Hotspot while a client is connected
    assert device._probe_saved_wifi_while_hotspot_active() is False
    assert stopped == []

    # Recent captive portal activity must also prevent active probe even with empty station dump
    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=6: (1, "", "not supported") if "ap-force" in cmd_args else (0, "", ""),
    )
    monkeypatch.setattr(device, "_LAST_CAPTIVE_ACTIVITY_AT", time.time())
    assert device._probe_saved_wifi_while_hotspot_active() is False
    assert stopped == []

    # When completely idle and reconnect fails -> probes once, then restarts Hotspot
    monkeypatch.setattr(device, "_LAST_CAPTIVE_ACTIVITY_AT", 0.0)
    monkeypatch.setattr(device, "_try_reconnect_saved_wifi", lambda iface=None, wait_seconds=15.0, scan_first=True: False)
    assert device._probe_saved_wifi_while_hotspot_active() is False
    assert stopped == [False]
    assert started == [True]

    # When completely idle and saved Wi-Fi returns -> stays connected
    stopped.clear()
    started.clear()
    monkeypatch.setattr(device, "_try_reconnect_saved_wifi", lambda iface=None, wait_seconds=15.0, scan_first=True: True)
    assert device._probe_saved_wifi_while_hotspot_active() is True
    assert stopped == [False]
    assert started == []


def test_probe_does_not_interrupt_manual_hotspot(monkeypatch):
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", True)
    monkeypatch.setattr(device, "_WIFI_CONNECTING_UNTIL", 0.0)
    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    called = []
    monkeypatch.setattr(device, "_has_working_ethernet", lambda: called.append(True) or True)
    assert device._probe_saved_wifi_while_hotspot_active() is False
    assert called == []


def test_try_reconnect_saved_wifi_scan_first_and_reconnect(tmp_path, monkeypatch):
    host_root = tmp_path / "host"
    (host_root / "etc").mkdir(parents=True)
    (host_root / "etc" / "perfient_wpa_sta.conf").write_text('network={\n  ssid="SavedNet"\n}\n', encoding="utf-8")

    monkeypatch.setattr(device, "HOST_ROOT", str(host_root))
    monkeypatch.setattr(device, "HOTSPOT_IFACE", "wlp4s0")
    monkeypatch.setattr(device, "_HOTSPOT_PREVIOUS_WIFI", None)
    monkeypatch.setattr(device, "_find_wifi_interface", lambda: "wlp4s0")
    monkeypatch.setattr(device, "_get_host_netplan_wifis", lambda: [])
    monkeypatch.setattr(device, "_get_host_wifi_profiles", lambda: [])
    monkeypatch.setattr(device, "_kill_wireless_daemons", lambda **kwargs: None)
    monkeypatch.setattr(device, "_has_working_ethernet", lambda: False)
    monkeypatch.setattr(device.time, "sleep", lambda _s: None)

    host_cmds = []
    monkeypatch.setattr(device, "_run_host_cmd", lambda cmd, timeout=10: host_cmds.append(cmd) or (0, "", ""))

    # 1. Out of range -> exits quickly after scan without invoking wpa_supplicant
    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=8: (0, "BSS 11:22:33:44:55:66(on wlp4s0)\n\tSSID: OtherNet\n", ""),
    )
    assert device._try_reconnect_saved_wifi(iface="wlp4s0", wait_seconds=5.0, scan_first=True) is False
    assert not any("wpa_supplicant -B" in c or "/etc/perfient_wpa_sta.conf" in c for c in host_cmds)

    # 2. In range -> starts wpa_supplicant, connects, and announces mDNS
    host_cmds.clear()
    announced = []
    monkeypatch.setattr(device, "_announce_mdns_identity", lambda: announced.append(True))
    monkeypatch.setattr(
        device,
        "_run_netns_cmd",
        lambda cmd_args, timeout=8: (0, "BSS 11:22:33:44:55:66(on wlp4s0)\n\tSSID: SavedNet\n", ""),
    )
    monkeypatch.setattr(device, "_has_working_wifi", lambda is_ap_active=False: True)
    assert device._try_reconnect_saved_wifi(iface="wlp4s0", wait_seconds=5.0, scan_first=True) is True
    assert any("/etc/perfient_wpa_sta.conf" in c for c in host_cmds)
    assert announced == [True]


def test_start_network_watchdog_skips_when_missing_host_appliance_mounts(monkeypatch):
    monkeypatch.setattr(device, "_WATCHDOG_STARTED", False)
    real_exists = os.path.exists
    monkeypatch.setattr(os.path, "exists", lambda p: True if p == "/.dockerenv" else real_exists(p))
    monkeypatch.setattr(device, "_has_host_appliance_mounts", lambda: False)

    spawned = []
    monkeypatch.setattr(device.threading, "Thread", lambda *a, **kw: spawned.append((a, kw)) or MagicMock())

    device.start_network_watchdog()

    assert device._WATCHDOG_STARTED is False
    assert spawned == []


def test_scan_wifi_networks_warns_when_missing_host_appliance_mounts(monkeypatch):
    monkeypatch.setattr(device, "_CACHED_WIFI_SCAN_RESULTS", [])
    monkeypatch.setattr(device, "_HOTSPOT_TRANSITION_UNTIL", 0.0)
    monkeypatch.setattr(device, "HOTSPOT_ACTIVE", False)
    monkeypatch.setattr(device, "_ensure_hotspot_tools", lambda: None)
    monkeypatch.setattr(device, "_find_wifi_interface", lambda allow_fallback=True: "wlan0" if allow_fallback else None)
    monkeypatch.setattr(device, "_is_hotspot_broadcasting", lambda iface=None: False)
    monkeypatch.setattr(device, "_run_host_cmd", lambda cmd, timeout=10: (1, "", ""))
    monkeypatch.setattr(device, "_get_host_wifi_profiles", lambda: [])
    monkeypatch.setattr(device, "_get_host_netplan_wifis", lambda: [])
    monkeypatch.setattr(device, "_get_network_info", lambda: {"is_wifi_supported": False, "connected_ssid": None})
    monkeypatch.setattr(device, "_has_host_appliance_mounts", lambda: False)
    real_exists = os.path.exists
    monkeypatch.setattr(os.path, "exists", lambda p: True if p == "/.dockerenv" else real_exists(p))

    res = device._scan_wifi_networks_internal()

    assert res["status"] == "warning"
    assert res["is_wifi_supported"] is False
    assert res["networks"] == []
    assert "docker-compose.appliance.yml" in res["message"]
    assert "operating via physical Ethernet (LAN)" not in res["message"]


def test_start_hotspot_ap_attempt2_does_not_trust_wpa_initialized_log_alone(monkeypatch):
    monkeypatch.setattr(device, "HOTSPOT_ACTIVE", False)
    monkeypatch.setattr(device, "HOTSPOT_MANUAL", False)
    monkeypatch.setattr(device, "HOTSPOT_SSID", None)
    monkeypatch.setattr(device, "HOTSPOT_IFACE", None)
    monkeypatch.setattr(device, "_LAST_HOTSPOT_ERROR", "")
    monkeypatch.setattr(device, "_CACHED_WIFI_SCAN_RESULTS", [{"ssid": "Neighbor"}])

    monkeypatch.setattr(device, "_find_wifi_interface", lambda allow_fallback=True: "wlan0")
    monkeypatch.setattr(device, "_get_hotspot_ssid", lambda: "Perfient_Setup_BOX1")
    monkeypatch.setattr(device, "_ensure_hotspot_tools", lambda: None)
    monkeypatch.setattr(device, "_has_hostapd_binary", lambda: False)
    monkeypatch.setattr(device, "_kill_wireless_daemons", lambda **kwargs: None)
    monkeypatch.setattr(device, "_get_core_docker_image", lambda: "perfient-core-os:local")
    monkeypatch.setattr(device, "_is_hotspot_broadcasting", lambda iface=None: False)
    monkeypatch.setattr(device, "_run_netns_cmd", lambda cmd_args, timeout=2: (1, "", ""))
    monkeypatch.setattr(device, "_run_host_cmd", lambda cmd, timeout=10: (1, "", ""))
    monkeypatch.setattr(device.time, "sleep", lambda _s: None)

    real_exists = os.path.exists
    monkeypatch.setattr(
        os.path,
        "exists",
        lambda p: True if p == "/var/run/docker.sock" else (False if "wpa_supplicant" in str(p) else real_exists(p)),
    )

    mock_container = MagicMock()
    mock_container.status = "running"
    mock_container.logs.return_value = b"Successfully initialized wpa_supplicant\n"

    mock_client = MagicMock()
    mock_client.containers.get.side_effect = Exception("not found")
    mock_client.containers.run.return_value = mock_container

    fake_docker = types.SimpleNamespace(from_env=MagicMock(return_value=mock_client))
    monkeypatch.setitem(sys.modules, "docker", fake_docker)

    ok, err = device._start_hotspot_ap(force=True, manual=False)

    assert ok is False
    assert device.HOTSPOT_ACTIVE is False
    assert "container hostapd" in err
    mock_container.stop.assert_called_once()
    mock_container.remove.assert_called_once()
