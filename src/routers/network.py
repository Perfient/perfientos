"""
Router and Network Gateway Management Router for Perfient Core.
Manages isolated containerized OpenWrt routing stack:
- Mode 1: Master Router & Modem Gateway (WAN via 2.5GbE Ethernet, LAN routing, NAT, Firewall, Wi-Fi 6E AP)
- Mode 2: Network Extender / Repeater (Client STA lock onto weak Wi-Fi, boosted local footprint AP rebroadcast)
- OpenWrt UCI configuration generation (/etc/config/network, wireless, dhcp, firewall)
- Hardware interface inspection & promiscuous mode activation helpers
"""
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import server
from core.config import DEFAULT_NETWORK_ROUTING, HOST_ROOT
from routers.auth import get_current_session_user

router = APIRouter(prefix="/api/network", tags=["network"])
logger = logging.getLogger(__name__)


def _load_routing_settings() -> Dict[str, Any]:
    """Load network routing configuration merged with defaults."""
    settings = server._load_box_settings()
    stored = settings.get("network_routing") or {}
    merged = dict(DEFAULT_NETWORK_ROUTING)
    merged.update(stored)
    return merged



def get_openwrt_config_dir(create: bool = True) -> Optional[Path]:
    """Resolve directory where OpenWrt configuration files are stored."""
    candidates = [
        Path("/openwrt_config"),
        Path("/app-config/openwrt_config"),
        Path(__file__).resolve().parent.parent.parent / "openwrt_config",
        Path.cwd() / "openwrt_config",
    ]
    for c in candidates:
        if c.is_dir():
            return c
    if not create:
        return None
    # Fallback: create openwrt_config at workspace root only when explicitly enabled
    target = Path(__file__).resolve().parent.parent.parent / "openwrt_config"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _get_host_interfaces() -> List[Dict[str, Any]]:
    """Inspect physical host network adapters from sysfs."""
    net_dirs = [
        f"{HOST_ROOT}/sys/class/net",
        "/host-sys/class/net",
        "/sys/class/net",
    ]
    active_net_dir = None
    for nd in net_dirs:
        if os.path.isdir(nd):
            entries = [e for e in os.listdir(nd) if e != "lo" and not e.startswith(("docker", "br-", "veth", "virbr"))]
            if entries:
                active_net_dir = nd
                break

    if not active_net_dir:
        for nd in net_dirs:
            if os.path.isdir(nd):
                active_net_dir = nd
                break

    interfaces = []
    if not active_net_dir or not os.path.isdir(active_net_dir):
        # Fallback defaults for GMKtec K8 Plus
        return [
            {"name": "enp2s0", "mac": "", "operstate": "up", "is_wifi": False, "speed": 2500, "promisc": False},
            {"name": "enp3s0", "mac": "", "operstate": "down", "is_wifi": False, "speed": 2500, "promisc": False},
            {"name": "wlan0", "mac": "", "operstate": "up", "is_wifi": True, "speed": 1200, "promisc": False},
        ]

    try:
        for ifname in sorted(os.listdir(active_net_dir)):
            if ifname == "lo" or ifname.startswith(("docker", "br-", "veth", "virbr")):
                continue
            if_path = os.path.join(active_net_dir, ifname)

            operstate = "unknown"
            try:
                with open(os.path.join(if_path, "operstate"), "r", encoding="utf-8") as f:
                    operstate = f.read().strip()
            except Exception:
                pass

            mac = ""
            try:
                with open(os.path.join(if_path, "address"), "r", encoding="utf-8") as f:
                    mac = f.read().strip()
            except Exception:
                pass

            speed = None
            try:
                with open(os.path.join(if_path, "speed"), "r", encoding="utf-8") as f:
                    val = int(f.read().strip())
                    if val > 0:
                        speed = val
            except Exception:
                pass

            wireless = os.path.exists(os.path.join(if_path, "wireless")) or ifname.startswith(("wl", "wlan"))

            # Check promiscuous mode via flags
            # IFF_PROMISC flag is 0x100 (256)
            promisc = False
            try:
                with open(os.path.join(if_path, "flags"), "r", encoding="utf-8") as f:
                    flags_val = int(f.read().strip(), 16)
                    promisc = bool(flags_val & 0x100)
            except Exception:
                pass

            if mac and mac != "00:00:00:00:00:00":
                interfaces.append({
                    "name": ifname,
                    "mac": mac,
                    "operstate": operstate,
                    "is_wifi": wireless,
                    "speed": speed,
                    "promisc": promisc,
                })
    except Exception as exc:
        logger.debug(f"Error enumerating interfaces: {exc}")

    if not interfaces:
        interfaces = [
            {"name": "enp2s0", "mac": "", "operstate": "up", "is_wifi": False, "speed": 2500, "promisc": False},
            {"name": "enp3s0", "mac": "", "operstate": "down", "is_wifi": False, "speed": 2500, "promisc": False},
            {"name": "wlan0", "mac": "", "operstate": "up", "is_wifi": True, "speed": 1200, "promisc": False},
        ]
    return interfaces


def _get_docker_container_status(container_name: str = "perfient_router_core") -> Dict[str, Any]:
    """Check status of OpenWrt container."""
    try:
        import docker
        client = docker.from_env(timeout=3)
        try:
            container = client.containers.get(container_name)
            return {
                "available": True,
                "status": container.status,  # "running", "exited", etc.
                "created": container.attrs.get("Created"),
                "image": container.image.tags if container.image else [],
            }
        except docker.errors.NotFound:
            return {"available": False, "status": "not_created"}
        finally:
            client.close()
    except Exception as exc:
        # Fallback to docker CLI
        try:
            res = subprocess.run(
                ["docker", "inspect", "--format", "{{.State.Status}}", container_name],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0:
                return {"available": True, "status": res.stdout.strip()}
            return {"available": False, "status": "not_created"}
        except Exception:
            return {"available": False, "status": "docker_unavailable", "detail": str(exc)}


def _set_interface_promisc(iface: str, enable: bool) -> bool:
    """Internally configure promiscuous mode on host network interface."""
    action = "on" if enable else "off"
    cmds = [
        ["chroot", HOST_ROOT, "ip", "link", "set", iface, "promisc", action],
        ["nsenter", "--target", "1", "--net", "ip", "link", "set", iface, "promisc", action],
        ["docker", "exec", "perfient_router_core", "ip", "link", "set", iface, "promisc", action],
        ["ip", "link", "set", iface, "promisc", action],
    ]
    for cmd in cmds:
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                logger.info(f"Promiscuous mode set to {action} on {iface} via {cmd[0]}")
                return True
        except Exception:
            pass
    return False


def _create_openwrt_container(client, container_name: str = "perfient_router_core"):
    """Create and start the OpenWrt container with the same settings as docker-compose.yml.
    The host path of ./openwrt_config is resolved from the core container's own bind mount
    (mounted at /openwrt_config), since bind sources must be host paths.
    """
    host_cfg_dir = None
    try:
        me = client.containers.get("core_os_backend")
        for m in me.attrs.get("Mounts", []):
            if m.get("Destination") == "/openwrt_config":
                host_cfg_dir = m.get("Source")
                break
    except Exception:
        pass
    if not host_cfg_dir:
        raise RuntimeError("Could not resolve host path for openwrt_config (is /openwrt_config mounted?)")

    client.containers.run(
        "openwrt/rootfs:latest",
        name=container_name,
        entrypoint=["/sbin/init"],
        privileged=True,
        network_mode="host",
        tty=True,
        stdin_open=True,
        cap_add=["NET_ADMIN", "SYS_MODULE"],
        volumes={host_cfg_dir: {"bind": "/etc/config", "mode": "rw"}},
        restart_policy={"Name": "unless-stopped"},
        detach=True,
    )


def _restart_or_stop_openwrt_container(action: str = "restart") -> Dict[str, Any]:
    """Control OpenWrt Docker container: start, stop, restart."""
    container_name = "perfient_router_core"
    try:
        import docker
        client = docker.from_env(timeout=10)
        try:
            container = client.containers.get(container_name)
            if action == "stop":
                try:
                    container.stop(timeout=5)
                except Exception:
                    try:
                        container.kill()
                    except Exception:
                        pass
                return {"status": "stopped"}
            elif action in ("start", "restart"):
                try:
                    container.restart(timeout=5)
                except Exception:
                    container.start()
                return {"status": "running"}
        except docker.errors.NotFound:
            if action in ("start", "restart"):
                # perfient-network-gate is behind the opt-in 'router' compose profile, so on a
                # fresh box the container may not exist yet. Create it with the same settings as
                # docker-compose.yml (the core image has no docker/compose CLI to do this).
                try:
                    _create_openwrt_container(client, container_name)
                    return {"status": "running"}
                except Exception as create_exc:
                    logger.warning(f"Could not create container {container_name}: {create_exc}")
                    return {"status": "error", "message": f"Could not create {container_name}: {create_exc}"}
            return {"status": "not_created", "message": f"Container {container_name} is not created yet."}
        finally:
            client.close()
    except Exception as exc:
        # Fallback to docker CLI
        try:
            if action == "stop":
                subprocess.run(["docker", "stop", "-t", "2", container_name], capture_output=True, timeout=10)
                return {"status": "stopped"}
            elif action in ("start", "restart"):
                subprocess.run(["docker", "restart", container_name], capture_output=True, timeout=10)
                return {"status": "running"}
        except Exception as cli_exc:
            logger.warning(f"Could not control container {container_name}: {cli_exc}")
            return {"status": "error", "message": str(cli_exc)}


def generate_openwrt_uci_configs(config: Dict[str, Any]) -> None:
    """Generate OpenWrt UCI configuration files (network, wireless, dhcp, firewall)."""
    mode = config.get("mode", "disabled")
    cfg_dir = get_openwrt_config_dir(create=mode in ("gateway", "repeater"))
    if cfg_dir is None:
        return
    cfg_dir.mkdir(parents=True, exist_ok=True)
    gateway = config.get("gateway", {})
    repeater = config.get("repeater", {})

    wan_iface = gateway.get("wan_interface", "enp2s0")
    lan_iface = gateway.get("lan_interface", "enp3s0")
    gw_lan_ip = gateway.get("lan_ip", "192.168.8.1")
    gw_lan_mask = gateway.get("lan_netmask", "255.255.255.0")
    wifi_ssid = gateway.get("wifi_ssid", "Perfient-Secure-6E")
    wifi_pwd = gateway.get("wifi_password", "PerfientSecurePassword123!")
    wifi_band = gateway.get("wifi_band", "5g")
    wifi_channel = gateway.get("wifi_channel", "auto")

    dhcp_start = gateway.get("dhcp_start", 100)
    dhcp_limit = gateway.get("dhcp_limit", 150)
    dhcp_lease = gateway.get("dhcp_lease", "12h")

    rep_upstream_ssid = repeater.get("upstream_ssid", "")
    rep_upstream_pwd = repeater.get("upstream_password", "")
    rep_boosted_ssid = repeater.get("boosted_ssid", "Perfient-Boosted-WiFi")
    rep_boosted_pwd = repeater.get("boosted_password", rep_upstream_pwd or "PerfientBoosted123!")
    rep_lan_ip = repeater.get("lan_ip", "192.168.18.1")
    rep_lan_mask = repeater.get("lan_netmask", "255.255.255.0")

    # 1. /etc/config/network
    if mode == "gateway":
        network_content = f"""# OpenWrt Network Configuration - Perfient Master Router & Modem Gateway
config interface 'loopback'
\toption device 'lo'
\toption proto 'static'
\toption ipaddr '127.0.0.1'
\toption netmask '255.0.0.0'

config device 'br_lan'
\toption name 'br-lan'
\toption type 'bridge'
\tlist ports '{lan_iface}'

config interface 'lan'
\toption device 'br-lan'
\toption proto 'static'
\toption ipaddr '{gw_lan_ip}'
\toption netmask '{gw_lan_mask}'
\toption ip6assign '60'

config interface 'wan'
\toption device '{wan_iface}'
\toption proto 'dhcp'

config interface 'wan6'
\toption device '{wan_iface}'
\toption proto 'dhcpv6'
"""
    elif mode == "repeater":
        network_content = f"""# OpenWrt Network Configuration - Perfient Network Extender / Repeater (WISP)
config interface 'loopback'
\toption device 'lo'
\toption proto 'static'
\toption ipaddr '127.0.0.1'
\toption netmask '255.0.0.0'

config interface 'lan'
\toption proto 'static'
\toption ipaddr '{rep_lan_ip}'
\toption netmask '{rep_lan_mask}'

config interface 'wwan'
\toption proto 'dhcp'
"""
    else:
        network_content = """# OpenWrt Network Configuration - Disabled
config interface 'loopback'
\toption device 'lo'
\toption proto 'static'
\toption ipaddr '127.0.0.1'
\toption netmask '255.0.0.0'
"""
    (cfg_dir / "network").write_text(network_content, encoding="utf-8")

    # 2. /etc/config/wireless
    if mode == "gateway":
        wireless_content = f"""# OpenWrt Wireless Configuration - Wi-Fi 6E Sovereign Access Point
config wifi-device 'radio0'
\toption type 'mac80211'
\toption channel '{wifi_channel}'
\toption band '{wifi_band}'
\toption htmode 'HE80'
\toption disabled '0'

config wifi-iface 'default_radio0'
\toption device 'radio0'
\toption network 'lan'
\toption mode 'ap'
\toption ssid '{wifi_ssid}'
\toption encryption 'sae-mixed'
\toption key '{wifi_pwd}'
"""
    elif mode == "repeater":
        wireless_content = f"""# OpenWrt Wireless Configuration - Wi-Fi Repeater / Extender
config wifi-device 'radio0'
\toption type 'mac80211'
\toption channel 'auto'
\toption disabled '0'

# Uplink connection to distant weak Wi-Fi signal
config wifi-iface 'wifinet_sta'
\toption device 'radio0'
\toption mode 'sta'
\toption network 'wwan'
\toption ssid '{rep_upstream_ssid}'
\toption encryption 'sae-mixed'
\toption key '{rep_upstream_pwd}'

# Local boosted rebroadcast AP footprint
config wifi-iface 'wifinet_ap'
\toption device 'radio0'
\toption mode 'ap'
\toption network 'lan'
\toption ssid '{rep_boosted_ssid}'
\toption encryption 'sae-mixed'
\toption key '{rep_boosted_pwd}'
"""
    else:
        wireless_content = """# OpenWrt Wireless Configuration - Disabled
config wifi-device 'radio0'
\toption type 'mac80211'
\toption disabled '1'
"""
    (cfg_dir / "wireless").write_text(wireless_content, encoding="utf-8")

    # 3. /etc/config/dhcp
    if mode == "gateway":
        dhcp_content = f"""# OpenWrt DHCP / DNSMasq Configuration - Gateway
config dnsmasq
\toption domainneeded '1'
\toption boguspriv '1'
\toption filterwin2k '0'
\toption localise_queries '1'
\toption rebind_protection '1'
\toption rebind_localhost '1'
\toption local '/lan/'
\toption domain 'lan'
\toption expandhosts '1'
\toption nonegcache '0'
\toption authoritative '1'
\toption readethers '1'
\toption leasefile '/tmp/dhcp.leases'
\toption resolvfile '/tmp/resolv.conf.d/resolv.conf.auto'

config dhcp 'lan'
\toption interface 'lan'
\toption start '{dhcp_start}'
\toption limit '{dhcp_limit}'
\toption leasetime '{dhcp_lease}'
\toption dhcpv4 'server'
\toption dhcpv6 'server'
\toption ra 'server'

config dhcp 'wan'
\toption interface 'wan'
\toption ignore '1'
"""
    elif mode == "repeater":
        dhcp_content = f"""# OpenWrt DHCP / DNSMasq Configuration - Repeater
config dnsmasq
\toption domainneeded '1'
\toption boguspriv '1'
\toption filterwin2k '0'
\toption localise_queries '1'
\toption domain 'lan'
\toption leasefile '/tmp/dhcp.leases'
\toption resolvfile '/tmp/resolv.conf.d/resolv.conf.auto'

config dhcp 'lan'
\toption interface 'lan'
\toption start '100'
\toption limit '150'
\toption leasetime '12h'
\toption dhcpv4 'server'

config dhcp 'wwan'
\toption interface 'wwan'
\toption ignore '1'
"""
    else:
        dhcp_content = """# OpenWrt DHCP Configuration - Disabled
"""
    (cfg_dir / "dhcp").write_text(dhcp_content, encoding="utf-8")

    # 4. /etc/config/firewall
    wan_target = "wan" if mode == "gateway" else "wwan"
    wan_list = (
        "\tlist network 'wan'\n\tlist network 'wan6'"
        if mode == "gateway"
        else "\tlist network 'wwan'"
    )

    firewall_content = f"""# OpenWrt Firewall Configuration - NAT & Packet Masquerading
config defaults
\toption syn_flood '1'
\toption input 'ACCEPT'
\toption output 'ACCEPT'
\toption forward 'REJECT'

config zone
\toption name 'lan'
\tlist network 'lan'
\toption input 'ACCEPT'
\toption output 'ACCEPT'
\toption forward 'ACCEPT'

config zone
\toption name 'wan'
{wan_list}
\toption input 'REJECT'
\toption output 'ACCEPT'
\toption forward 'REJECT'
\toption masq '1'
\toption mtu_fix '1'

config forwarding
\toption src 'lan'
\toption dest 'wan'

config rule
\toption name 'Allow-DHCP-Renew'
\toption src 'wan'
\toption proto 'udp'
\toption dest_port '68'
\toption target 'ACCEPT'
\toption family 'ipv4'

config rule
\toption name 'Allow-Ping'
\toption src 'wan'
\toption proto 'icmp'
\toption icmp_type 'echo-request'
\toption family 'ipv4'
\toption target 'ACCEPT'
"""
    (cfg_dir / "firewall").write_text(firewall_content, encoding="utf-8")
    logger.info(f"OpenWrt UCI configuration generated for mode '{mode}' in {cfg_dir}")


class GatewayConfigRequest(BaseModel):
    wan_interface: Optional[str] = "enp2s0"
    lan_interface: Optional[str] = "enp3s0"
    lan_ip: Optional[str] = "192.168.8.1"
    lan_netmask: Optional[str] = "255.255.255.0"
    wifi_ssid: Optional[str] = "Perfient-Secure-6E"
    wifi_password: Optional[str] = "PerfientSecurePassword123!"
    wifi_band: Optional[str] = "5g"
    wifi_channel: Optional[str] = "auto"
    dhcp_enabled: Optional[bool] = True
    dhcp_start: Optional[int] = 100
    dhcp_limit: Optional[int] = 150
    dhcp_lease: Optional[str] = "12h"
    nat_masquerade: Optional[bool] = True
    firewall_enabled: Optional[bool] = True


class RepeaterConfigRequest(BaseModel):
    upstream_ssid: str
    upstream_password: Optional[str] = ""
    upstream_bssid: Optional[str] = ""
    boosted_ssid: Optional[str] = "Perfient-Boosted-WiFi"
    boosted_password: Optional[str] = ""
    lan_ip: Optional[str] = "192.168.18.1"
    lan_netmask: Optional[str] = "255.255.255.0"
    dhcp_enabled: Optional[bool] = True


class NetworkRoutingUpdateRequest(BaseModel):
    mode: str  # "disabled", "gateway", "repeater"
    gateway: Optional[GatewayConfigRequest] = None
    repeater: Optional[RepeaterConfigRequest] = None


class PromiscRequest(BaseModel):
    interface: str
    enabled: bool = True


@router.get("/routing")
def get_network_routing_settings(user: str = Depends(get_current_session_user)):
    """Retrieve current OpenWrt routing mode, configuration, and interface status."""
    settings = server._load_box_settings()
    stored = settings.get("network_routing") or {}
    
    # Merge with default structure
    merged = dict(DEFAULT_NETWORK_ROUTING)
    merged.update(stored)

    # Physical interfaces & promiscuous state
    interfaces = _get_host_interfaces()
    container_info = _get_docker_container_status("perfient_router_core")

    # If routing mode is disabled, ensure container is stopped and not stuck in restart loop
    if merged.get("mode", "disabled") == "disabled":
        if container_info.get("status") in ("restarting", "running"):
            _restart_or_stop_openwrt_container("stop")
            container_info["status"] = "stopped"

    # Dynamically bind detected real hardware Ethernet cards for default gateway ports
    eth_interfaces = [i["name"] for i in interfaces if not i.get("is_wifi")]
    if eth_interfaces:
        gw = merged.setdefault("gateway", {})
        if not gw.get("wan_interface") or (gw["wan_interface"] == "enp2s0" and "eno1" in eth_interfaces):
            gw["wan_interface"] = eth_interfaces[0]
        if not gw.get("lan_interface") or (gw["lan_interface"] == "enp3s0" and len(eth_interfaces) > 1 and eth_interfaces[1] != "enp3s0"):
            gw["lan_interface"] = eth_interfaces[1] if len(eth_interfaces) > 1 else eth_interfaces[0]

    # Check existence of openwrt_config files
    cfg_dir = get_openwrt_config_dir(create=False)
    has_configs = bool(cfg_dir and (cfg_dir / "network").is_file() and (cfg_dir / "wireless").is_file())

    return {
        "routing": merged,
        "interfaces": interfaces,
        "container": container_info,
        "config_path": str(cfg_dir) if cfg_dir else "",
        "configs_initialized": has_configs,
    }


@router.post("/routing")
def update_network_routing_settings(
    payload: NetworkRoutingUpdateRequest,
    user: str = Depends(get_current_session_user),
):
    """Update routing mode, write OpenWrt configs, and manage router container."""
    if payload.mode not in ("disabled", "gateway", "repeater"):
        raise HTTPException(status_code=400, detail="Invalid routing mode. Must be 'disabled', 'gateway', or 'repeater'.")

    settings = server._load_box_settings()
    current_routing = settings.get("network_routing") or dict(DEFAULT_NETWORK_ROUTING)

    current_routing["mode"] = payload.mode
    if payload.gateway is not None:
        gw_dict = payload.gateway.dict(exclude_unset=True)
        current_routing.setdefault("gateway", {}).update(gw_dict)

    if payload.repeater is not None:
        rep_dict = payload.repeater.dict(exclude_unset=True)
        current_routing.setdefault("repeater", {}).update(rep_dict)

    # Automatically configure promiscuous mode internally according to selected mode
    interfaces = _get_host_interfaces()
    eth_interfaces = [i["name"] for i in interfaces if not i.get("is_wifi")]
    wifi_interfaces = [i["name"] for i in interfaces if i.get("is_wifi")]

    if payload.mode == "gateway":
        gw_cfg = current_routing.get("gateway", {})
        wan_if = gw_cfg.get("wan_interface") or (eth_interfaces[0] if eth_interfaces else None)
        lan_if = gw_cfg.get("lan_interface") or (eth_interfaces[1] if len(eth_interfaces) > 1 else None)
        wifi_if = wifi_interfaces[0] if wifi_interfaces else None
        for target_if in [wan_if, lan_if, wifi_if]:
            if target_if:
                _set_interface_promisc(target_if, True)

    elif payload.mode == "repeater":
        wifi_if = wifi_interfaces[0] if wifi_interfaces else None
        lan_if = eth_interfaces[0] if eth_interfaces else None
        for target_if in [wifi_if, lan_if]:
            if target_if:
                _set_interface_promisc(target_if, True)

    elif payload.mode == "disabled":
        # Turn off promiscuous mode on all interfaces
        for if_info in interfaces:
            _set_interface_promisc(if_info["name"], False)

    # Generate OpenWrt UCI configuration files
    try:
        generate_openwrt_uci_configs(current_routing)
    except Exception as exc:
        logger.error(f"Failed to generate OpenWrt UCI configurations: {exc}")
        raise HTTPException(status_code=500, detail=f"Failed to generate OpenWrt configurations: {exc}")

    # Manage OpenWrt container
    container_result = None
    if payload.mode == "disabled":
        container_result = _restart_or_stop_openwrt_container("stop")
    else:
        container_result = _restart_or_stop_openwrt_container("restart")

    settings["network_routing"] = current_routing
    server._save_box_settings(settings)

    return {
        "status": "success",
        "mode": payload.mode,
        "routing": current_routing,
        "container_action": container_result,
        "message": f"Network routing set to '{payload.mode}'. OpenWrt configurations applied.",
    }


@router.post("/routing/restart")
def restart_router_core(user: str = Depends(get_current_session_user)):
    """Restart the perfient_router_core OpenWrt container."""
    settings = server._load_box_settings()
    current_routing = settings.get("network_routing") or dict(DEFAULT_NETWORK_ROUTING)
    generate_openwrt_uci_configs(current_routing)
    result = _restart_or_stop_openwrt_container("restart")
    return {"status": "success", "result": result}


@router.post("/scan")
def scan_extender_wifi(user: str = Depends(get_current_session_user)):
    """Scan for available Wi-Fi networks specifically for Network Extender / Repeater pairing."""
    from routers.device import scan_wifi_networks as dev_scan_wifi
    # Leverage the battle-tested Wi-Fi scanner from device router
    return dev_scan_wifi(user=user)


@router.post("/promisc")
def toggle_promiscuous_mode(
    payload: PromiscRequest,
    user: str = Depends(get_current_session_user),
):
    """Enable or disable promiscuous mode on physical interface for OpenWrt packet forwarding."""
    iface = payload.interface.strip()
    if not iface or any(c in iface for c in ";|&$`\\"):
        raise HTTPException(status_code=400, detail="Invalid interface name.")

    action = "on" if payload.enabled else "off"
    command_str = f"sudo ip link set {iface} promisc {action}"

    cmd_candidates = [
        ["ip", "link", "set", iface, "promisc", action],
        ["chroot", HOST_ROOT, "ip", "link", "set", iface, "promisc", action],
    ]

    executed = False
    error_msg = ""
    for cmd in cmd_candidates:
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                executed = True
                break
            else:
                error_msg = res.stderr.strip() or res.stdout.strip()
        except Exception as exc:
            error_msg = str(exc)

    return {
        "interface": iface,
        "promisc_enabled": payload.enabled,
        "direct_applied": executed,
        "command": command_str,
        "message": (
            f"Promiscuous mode set to {action} on {iface}."
            if executed
            else f"Host permission required. Run '{command_str}' on host terminal."
        ),
        "detail": error_msg if not executed else None,
    }
