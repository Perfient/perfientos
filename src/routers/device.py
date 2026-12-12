"""
Appliance Device Controls Router for Perfient Core.
Provides system-level control features:
- Power Off & Restart
- Network management (display interfaces, scan & connect to Wi-Fi)
- Language configuration
- About system properties (CPU, RAM, storage, uptime, OS/kernel) & check for updates
"""
import logging
import os
import platform
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import server
from core.config import DATA_DIR, HOST_ROOT, resolve_remote_access_config
from routers.auth import get_current_session_user

router = APIRouter(prefix="/api/device", tags=["device"])
logger = logging.getLogger(__name__)


class NetworkConnectRequest(BaseModel):
    ssid: str
    password: str = ""


class LanguageUpdateRequest(BaseModel):
    language: str  # "en", "de", "fr", "es", "it", "nl"


SUPPORTED_LANGUAGES = {
    "en": "English",
    "de": "Deutsch (German)",
    "fr": "Français (French)",
    "es": "Español (Spanish)",
    "it": "Italiano (Italian)",
    "nl": "Nederlands (Dutch)",
}


def _execute_host_power_action(action: str = "poweroff"):
    """Safely executes physical host shutdown or reboot from inside the container.
    Cascade:
    1. Host D-Bus systemd Manager call (PowerOff / Reboot)
    2. chroot HOST_ROOT systemctl / shutdown / poweroff / reboot
    3. Container direct shutdown fallback
    4. Kernel SysRq trigger fallback ('o' for poweroff, 'b' for reboot)
    """
    if os.name == 'nt':
        logger.info(f"Windows development environment: host {action} simulated.")
        return

    def _do_action():
        time.sleep(2.0)
        logger.warning(f"Initiating remote host {action} sequence...")

        # 1. Systemd D-Bus invocation (cleanest and most direct from container to host systemd)
        dbus_method = "org.freedesktop.systemd1.Manager.PowerOff" if action == "poweroff" else "org.freedesktop.systemd1.Manager.Reboot"
        for sock in ["/run/dbus/system_bus_socket", "/var/run/dbus/system_bus_socket"]:
            if os.path.exists(sock):
                try:
                    res = subprocess.run([
                        "dbus-send", "--system", "--print-reply",
                        "--dest=org.freedesktop.systemd1",
                        "/org/freedesktop/systemd1",
                        dbus_method
                    ], capture_output=True, text=True, timeout=10)
                    if res.returncode == 0:
                        logger.info(f"Host {action} successfully triggered via systemd D-Bus.")
                        return
                except Exception as exc:
                    logger.debug(f"D-Bus {action} attempt: {exc}")

        # 2. Chroot HOST_ROOT execution
        if HOST_ROOT and os.path.isdir(HOST_ROOT) and HOST_ROOT != "/":
            chroot_cmds = [
                ["chroot", HOST_ROOT, "systemctl", action, "-i"],
                ["chroot", HOST_ROOT, "systemctl", action],
                ["chroot", HOST_ROOT, "shutdown", "-h" if action == "poweroff" else "-r", "now"],
                ["chroot", HOST_ROOT, "poweroff" if action == "poweroff" else "reboot", "-f"],
            ]
            for cmd in chroot_cmds:
                try:
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                    if res.returncode == 0:
                        logger.info(f"Host {action} successfully executed via chroot ({' '.join(cmd)}).")
                        return
                except Exception as exc:
                    logger.debug(f"chroot cmd failed: {exc}")

        # 3. Direct container execution (if running bare-metal)
        try:
            flag = "-h" if action == "poweroff" else "-r"
            subprocess.run(["shutdown", flag, "now"], capture_output=True, timeout=10)
        except Exception:
            pass

        # 4. Kernel SysRq trigger fallback ('o' for powerOff, 'b' for reBoot)
        sysrq_key = "o" if action == "poweroff" else "b"
        for sysrq_path in ["/host-proc/sysrq-trigger", "/proc/sysrq-trigger"]:
            if os.path.exists(sysrq_path):
                try:
                    with open(sysrq_path, "w") as f:
                        f.write(f"{sysrq_key}\n")
                    logger.warning(f"Host {action} triggered via SysRq {sysrq_path}")
                    return
                except Exception as exc:
                    logger.debug(f"SysRq trigger failed on {sysrq_path}: {exc}")

    threading.Thread(target=_do_action, daemon=True).start()


@router.post("/poweroff")
def power_off_device(user: str = Depends(get_current_session_user)):
    """Power off / shut down the Perfient box safely."""
    logger.warning(f"User {user} initiated device power off.")
    action_file = Path("/app-config/power_action")
    try:
        if action_file.parent.is_dir():
            action_file.write_text("poweroff\n", encoding="utf-8")
    except Exception:
        pass

    try:
        _execute_host_power_action("poweroff")
    except Exception as exc:
        logger.warning(f"Could not execute host poweroff sequence: {exc}")

    return {
        "status": "shutting_down",
        "message": "Perfient Box is shutting down and powering off remotely. To turn it back on later, press the physical power switch on the box.",
        "countdown_seconds": 3,
    }


@router.post("/restart")
def restart_device(user: str = Depends(get_current_session_user)):
    """Reboot / restart the Perfient box safely."""
    logger.warning(f"User {user} initiated device reboot.")
    action_file = Path("/app-config/power_action")
    try:
        if action_file.parent.is_dir():
            action_file.write_text("reboot\n", encoding="utf-8")
    except Exception:
        pass

    try:
        _execute_host_power_action("reboot")
    except Exception as exc:
        logger.warning(f"Could not execute host reboot sequence: {exc}")

    return {
        "status": "restarting",
        "message": "Perfient Box is restarting remotely. The web interface will automatically reconnect once boot is complete.",
        "countdown_seconds": 3,
    }


@router.post("/factory-reset")
def factory_reset_device(request: Request, user: str = Depends(get_current_session_user)):
    """Factory Reset:
    1. Resets Linux root account username & password to 'perfientadmin'
    2. Clears all custom user accounts and resets box_users to perfientadmin
    3. Clears chat database, sessions, application launch tokens, and secrets
    4. Resets system settings to default and explicitly stops and disables remote tunnel
    5. Clears user data storage directories and installed third-party apps
    6. Safely initiates a device restart
    """
    logger.warning(f"FACTORY RESET initiated by user: {user}")

    errors = []

    # 1. Reset root account password and create/reset perfientadmin OS user with password perfientadmin
    try:
        from routers.users import _run_system_cmd, _update_shadow_password_direct, _get_all_os_users, _remove_os_user_from_files
        hash_val = server._generate_password_hash("perfientadmin")
        
        # Reset Linux root password to perfientadmin
        pw_ok = False
        if hash_val:
            pw_ok = _update_shadow_password_direct("root", hash_val)
        if not pw_ok and hash_val:
            pw_ok, _ = _run_system_cmd(["usermod", "-p", hash_val, "root"])
        if not pw_ok:
            pw_ok, _ = _run_system_cmd(["chpasswd"], input_text="root:perfientadmin\n")
        logger.info("Factory reset: Linux root password set to perfientadmin (success=%s)", pw_ok)

        # Ensure perfientadmin OS account exists and has password perfientadmin
        admin_ok = False
        if server._os_user_exists("perfientadmin"):
            if hash_val:
                admin_ok = _update_shadow_password_direct("perfientadmin", hash_val)
            if not admin_ok and hash_val:
                admin_ok, _ = _run_system_cmd(["usermod", "-p", hash_val, "perfientadmin"])
            if not admin_ok:
                admin_ok, _ = _run_system_cmd(["chpasswd"], input_text="perfientadmin:perfientadmin\n")
        else:
            server._create_os_user("perfientadmin", "perfientadmin")
            admin_ok = True
        logger.info("Factory reset: perfientadmin account configured (success=%s)", admin_ok)

        # Collect and purge all custom non-administrative OS user accounts
        custom_users = set()
        try:
            with server._connect_auth_db() as conn:
                for row in conn.execute("SELECT username FROM box_users").fetchall():
                    if row["username"]:
                        custom_users.add(row["username"].strip().lower())
        except Exception:
            pass

        for u in _get_all_os_users():
            custom_users.add(u.strip().lower())

        for home_base in ["/home", f"{HOST_ROOT}/home"]:
            if os.path.isdir(home_base):
                try:
                    for hname in os.listdir(home_base):
                        hpath = os.path.join(home_base, hname)
                        if hname not in {"perfientadmin", "root", "admin", "lost+found"} and os.path.isdir(hpath):
                            custom_users.add(hname.strip().lower())
                except Exception:
                    pass

        for u in custom_users:
            if u in {"perfientadmin", "root", "admin"}:
                continue
            logger.info(f"Factory reset: Purging custom user account: {u}")
            try:
                _run_system_cmd(["userdel", "-f", "-r", u])
                _remove_os_user_from_files(u)
                for home_base in ["/home", f"{HOST_ROOT}/home"]:
                    u_home = os.path.join(home_base, u)
                    if os.path.exists(u_home):
                        try:
                            shutil.rmtree(u_home, ignore_errors=True)
                        except Exception:
                            pass
            except Exception as exc:
                logger.warning(f"Factory reset: Error purging custom user {u}: {exc}")
    except Exception as exc:
        logger.warning(f"Factory reset: Could not update accounts: {exc}")
    # 2. Immediately clear all active sessions, tickets, tokens and reset box_users in auth db
    try:
        with server._connect_auth_db() as conn:
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM app_launch_tickets")
            conn.execute("DELETE FROM app_access_tokens")
            conn.execute("DELETE FROM box_users")
            conn.execute("INSERT OR REPLACE INTO box_users (username, created_at) VALUES (?, ?)",
                         ("perfientadmin", time.time()))
            conn.commit()
    except Exception as exc:
        logger.warning(f"Factory reset: Could not clear auth database: {exc}")
        errors.append(f"Auth DB reset: {exc}")

    def _deferred_factory_reset_cleanup():
        # Short pause (1.5 seconds) to guarantee the HTTP response is fully flushed to the client socket
        time.sleep(1.5)
        # Clear chat and document indexing databases
        try:
            for db_path_attr in ["CHAT_DB_PATH", "DOC_INDEX_DB"]:
                db_file = getattr(server, db_path_attr, None)
                if db_file and os.path.isfile(db_file):
                    os.remove(db_file)
        except Exception as exc:
            logger.warning(f"Factory reset deferred: Could not remove chats/doc DB: {exc}")

        # Stop and remove installed third-party apps
        try:
            import docker
            client = docker.from_env(timeout=10)
            try:
                for container in client.containers.list(all=True):
                    labels = getattr(container, "attrs", {}).get("Config", {}).get("Labels", {}) or {}
                    if labels.get("com.perfient.managed") == "true" or container.name.startswith("perfient-app-"):
                        try:
                            container.stop(timeout=5)
                            container.remove(v=True, force=True)
                        except Exception:
                            pass
            finally:
                client.close()
        except Exception as exc:
            logger.warning(f"Factory reset deferred: Docker app cleanup error: {exc}")

        # Disable and stop remote cloud tunnel, reset settings to defaults
        try:
            server._apply_device_access_tunnel(False)
        except Exception as exc:
            logger.warning(f"Factory reset deferred: Could not stop tunnel: {exc}")

        # Wipe all contents under DATA_DIR (/data) and host mount (/mnt/storage/8tb_archive)
        def _remove_readonly(func, path, exc_info):
            try:
                os.chmod(path, 0o777)
                func(path)
            except Exception:
                pass

        target_dirs = []
        data_dir = getattr(server, "DATA_DIR", "/data")
        if data_dir and os.path.exists(data_dir):
            target_dirs.append(data_dir)
        host_archive = "/mnt/storage/8tb_archive"
        if os.path.exists(host_archive) and os.path.abspath(host_archive) != os.path.abspath(data_dir):
            target_dirs.append(host_archive)
        host_root_archive = os.path.join(getattr(server, "HOST_ROOT", "/"), "mnt/storage/8tb_archive")
        if os.path.exists(host_root_archive) and all(os.path.abspath(host_root_archive) != os.path.abspath(d) for d in target_dirs):
            target_dirs.append(host_root_archive)

        for base_dir in target_dirs:
            try:
                if not os.path.isdir(base_dir):
                    continue
                for entry_name in os.listdir(base_dir):
                    # Do not delete the .perfient system directory (which holds auth.sqlite3 for perfientadmin user)
                    if entry_name == ".perfient":
                        continue
                    entry_path = os.path.join(base_dir, entry_name)
                    try:
                        if os.path.islink(entry_path) or os.path.isfile(entry_path):
                            try:
                                os.chmod(entry_path, 0o777)
                            except Exception:
                                pass
                            os.unlink(entry_path)
                        elif os.path.isdir(entry_path):
                            shutil.rmtree(entry_path, onerror=_remove_readonly)
                    except Exception as item_err:
                        logger.warning(f"Factory reset deferred: Could not remove {entry_path}: {item_err}")
            except Exception as exc:
                logger.warning(f"Factory reset deferred: Could not clean base directory {base_dir}: {exc}")

        # Also clean any leftover custom home folders under /home and {HOST_ROOT}/home
        for home_base in ["/home", f"{HOST_ROOT}/home"]:
            if os.path.isdir(home_base):
                try:
                    for hname in os.listdir(home_base):
                        if hname not in {"perfientadmin", "root", "admin", "lost+found"}:
                            hpath = os.path.join(home_base, hname)
                            try:
                                if os.path.islink(hpath) or os.path.isfile(hpath):
                                    os.unlink(hpath)
                                elif os.path.isdir(hpath):
                                    shutil.rmtree(hpath, onerror=_remove_readonly)
                            except Exception:
                                pass
                except Exception as exc:
                    logger.warning(f"Factory reset deferred: Could not clean home directories in {home_base}: {exc}")

        # Also execute host-level shell command via _run_system_cmd to guarantee any root/Docker created folders (e.g. Workspace) are wiped
        try:
            from routers.users import _run_system_cmd
            clean_cmd = [
                "sh", "-c",
                "find /mnt/storage/8tb_archive -mindepth 1 -maxdepth 1 ! -name '.perfient' -exec rm -rf {} + 2>/dev/null || true"
            ]
            _run_system_cmd(clean_cmd)
        except Exception as exc:
            logger.warning(f"Factory reset deferred: Host storage cleanup via system command failed: {exc}")

        # Recreate clean default storage folders (Documents, Photos, Finance, AI_Output)
        for base_dir in target_dirs:
            for default_folder in ["Documents", "Photos", "Finance", "AI_Output"]:
                folder_path = os.path.join(base_dir, default_folder)
                try:
                    os.makedirs(folder_path, mode=0o777, exist_ok=True)
                    try:
                        os.chmod(folder_path, 0o777)
                    except Exception:
                        pass
                except Exception as exc:
                    logger.warning(f"Factory reset deferred: Could not recreate default folder {folder_path}: {exc}")

        # Clear all saved Wi-Fi profiles and network configurations
        try:
            dbus_socket = None
            for p in [
                "/var/run/dbus/system_bus_socket",
                "/run/dbus/system_bus_socket",
                f"{HOST_ROOT}/var/run/dbus/system_bus_socket",
                f"{HOST_ROOT}/run/dbus/system_bus_socket",
            ]:
                if os.path.exists(p):
                    dbus_socket = p
                    break

            sub_env = os.environ.copy()
            if dbus_socket:
                sub_env["DBUS_SYSTEM_BUS_ADDRESS"] = f"unix:path={dbus_socket}"
            sub_env["PATH"] = sub_env.get("PATH", "") + ":/usr/bin:/bin:/usr/sbin:/sbin"

            # 1. Disconnect any active Wi-Fi connections immediately
            wifi_iface = _find_wifi_interface() or "wlan0"
            for discon_cmd in [
                ["nmcli", "dev", "disconnect", wifi_iface],
                ["chroot", HOST_ROOT, "nmcli", "dev", "disconnect", wifi_iface],
            ]:
                try:
                    subprocess.run(discon_cmd, env=sub_env, capture_output=True, timeout=5)
                except Exception:
                    pass

            # 2. Delete NetworkManager saved Wi-Fi connections via nmcli
            nm_cmds = [
                ["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"],
                ["chroot", HOST_ROOT, "nmcli", "-t", "-f", "NAME,TYPE", "connection", "show"],
            ]
            for get_con_cmd in nm_cmds:
                try:
                    res = subprocess.run(get_con_cmd, env=sub_env, capture_output=True, text=True, timeout=5)
                    if res.returncode == 0 and res.stdout.strip():
                        for line in res.stdout.splitlines():
                            parts = line.strip().split(":")
                            if len(parts) >= 2 and "wireless" in parts[1].lower():
                                con_name = parts[0]
                                subprocess.run(["nmcli", "connection", "delete", con_name], env=sub_env, capture_output=True, timeout=5)
                                subprocess.run(["chroot", HOST_ROOT, "nmcli", "connection", "delete", con_name], env=sub_env, capture_output=True, timeout=5)
                                logger.info(f"Factory reset: Deleted saved Wi-Fi connection profile '{con_name}'")
                        break
                except Exception:
                    pass

            # 3. Direct host-level execution via _run_system_cmd to wipe NM wireless connections,
            # wpa_supplicant configs, lease files, and flush wireless IP
            try:
                from routers.users import _run_system_cmd
                system_wifi_wipe_script = (
                    f"nmcli dev disconnect {wifi_iface} 2>/dev/null || true; "
                    "nmcli -t -f UUID,TYPE connection show 2>/dev/null | grep -i 'wireless\\|802-11-wireless' | awk -F: '{print $1}' | xargs -r -n1 nmcli connection delete 2>/dev/null || true; "
                    "find /etc/NetworkManager/system-connections/ -type f -exec grep -l -E '(\\[wifi\\]|type=wifi|802-11-wireless)' {} + 2>/dev/null | xargs -r rm -f 2>/dev/null || true; "
                    "rm -f /etc/wpa_supplicant/wpa_supplicant*.conf 2>/dev/null || true; "
                    "rm -f /var/lib/NetworkManager/*lease* /var/lib/dhcp/* 2>/dev/null || true; "
                    f"ip addr flush dev {wifi_iface} 2>/dev/null || true; "
                    "systemctl restart NetworkManager 2>/dev/null || nmcli connection reload 2>/dev/null || true"
                )
                _run_system_cmd(["sh", "-c", system_wifi_wipe_script])
                logger.info("Factory reset: Executed host-level Wi-Fi wipe script successfully.")
            except Exception as exc:
                logger.warning(f"Factory reset: Host-level Wi-Fi wipe failed: {exc}")

            # 4. Delete NetworkManager system-connections files on disk directly
            for nm_dir in [
                f"{HOST_ROOT}/etc/NetworkManager/system-connections",
                "/etc/NetworkManager/system-connections",
            ]:
                if os.path.isdir(nm_dir):
                    try:
                        for fname in os.listdir(nm_dir):
                            fpath = os.path.join(nm_dir, fname)
                            try:
                                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                                    cnt = f.read()
                                if "[wifi]" in cnt or "type=wifi" in cnt or "802-11-wireless" in cnt:
                                    os.remove(fpath)
                                    logger.info(f"Factory reset: Removed wireless connection file {fpath}")
                            except Exception:
                                pass
                    except Exception as exc:
                        logger.warning(f"Factory reset: Error removing connection files in {nm_dir}: {exc}")

            # 5. Clear Wi-Fi access-points from netplan configurations
            for np_dir in [f"{HOST_ROOT}/etc/netplan", "/etc/netplan"]:
                if os.path.isdir(np_dir):
                    try:
                        for fname in os.listdir(np_dir):
                            if fname.endswith((".yaml", ".yml")):
                                fpath = os.path.join(np_dir, fname)
                                try:
                                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                                        lines = f.readlines()
                                    if any("access-points:" in line or "wifis:" in line for line in lines):
                                        # Filter out Wi-Fi configuration blocks from netplan
                                        new_lines = []
                                        skipping_wifi = False
                                        for line in lines:
                                            if line.strip().startswith("wifis:"):
                                                skipping_wifi = True
                                                continue
                                            if skipping_wifi and (not line.startswith(" ") and not line.startswith("\t") and line.strip()):
                                                skipping_wifi = False
                                            if not skipping_wifi:
                                                new_lines.append(line)
                                        with open(fpath, "w", encoding="utf-8") as f:
                                            f.writelines(new_lines)
                                        logger.info(f"Factory reset: Cleaned Wi-Fi access-points from {fpath}")
                                except Exception:
                                    pass
                    except Exception as exc:
                        logger.warning(f"Factory reset: Error cleaning netplan in {np_dir}: {exc}")

            # 6. Stop and disable OpenWrt routing stack & restore default disabled config
            try:
                from routers.network import (
                    generate_openwrt_uci_configs,
                    _restart_or_stop_openwrt_container,
                    DEFAULT_NETWORK_ROUTING,
                )
                generate_openwrt_uci_configs(DEFAULT_NETWORK_ROUTING)
                _restart_or_stop_openwrt_container("stop")
                logger.info("Factory reset: OpenWrt routing container stopped and reset to disabled defaults.")
            except Exception as exc:
                logger.warning(f"Factory reset: Could not reset OpenWrt container: {exc}")

            # 7. Stop any active setup hotspot AP
            try:
                _stop_hotspot_ap()
            except Exception:
                pass

        except Exception as exc:
            logger.warning(f"Factory reset deferred: Error clearing network settings: {exc}")

        # Signal hardware action / reboot
        action_file = Path("/app-config/power_action")
        try:
            if action_file.parent.is_dir():
                action_file.write_text("reboot\n", encoding="utf-8")
        except Exception:
            pass

        try:
            if os.name != 'nt':
                subprocess.Popen(["sh", "-c", "sleep 2 && (shutdown -r now || reboot || init 6)"])
            else:
                logger.info("Windows development environment: factory reset reboot simulated.")
        except Exception as exc:
            logger.warning(f"Factory reset deferred: Could not execute reboot: {exc}")

    # Reset settings synchronously
    try:
        default_settings = dict(server.DEFAULT_BOX_SETTINGS)
        default_settings["device_access"] = False
        default_settings["ai_write_access"] = False
        default_settings["internet_access"] = False
        default_settings["wifi_network"] = {}
        default_settings["network_routing"] = dict(server.DEFAULT_NETWORK_ROUTING)
        server._save_box_settings(default_settings)
        server.COOKIE_SECURE = False
    except Exception as exc:
        logger.warning(f"Factory reset: Could not save default settings: {exc}")
        errors.append(f"Settings reset: {exc}")

    # Launch cleanup & reboot in background thread
    threading.Thread(target=_deferred_factory_reset_cleanup, name="factory-reset-cleanup", daemon=True).start()

    _, local_domain = _get_device_access_domains()
    res_body = {
        "ok": True,
        "status": "restarting",
        "username": "perfientadmin",
        "local_access_url": local_domain,
        "message": f"Factory reset complete. The appliance is restarting. Access will be available at {local_domain} with username and password 'perfientadmin'.",
        "countdown_seconds": 5,
    }
    response = JSONResponse(content=res_body)
    secure_flag = "; Secure" if server._is_cookie_secure(request) else ""
    response.headers.append(
        "Set-Cookie",
        f"perfient_session=; Path=/; HttpOnly; SameSite=Lax; Expires=Thu, 01 Jan 1970 00:00:00 GMT{secure_flag}"
    )
    return response


class DeviceTunnelUpdateRequest(BaseModel):
    enabled: bool


class DeviceRemoteAccessConfigRequest(BaseModel):
    provider: str  # "own" or "perfient"
    public_base_url: str = ""
    frp_server_addr: str = ""
    frp_server_port: int = 7000
    frp_auth_token: str = ""
    frp_subdomain: str = ""
    frp_ssh_remote_port: int = 6000


_SUBDOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _get_device_access_domains(settings: Optional[dict] = None) -> Tuple[str, str]:
    remote_domain = resolve_remote_access_config()["remote_domain"]
    if not remote_domain and isinstance(settings, dict):
        saved_cfg = settings.get("remote_access_config")
        if isinstance(saved_cfg, dict):
            saved_pub = str(saved_cfg.get("public_base_url") or "").strip().rstrip("/")
            saved_sub = str(saved_cfg.get("frp_subdomain") or "").strip().lower()
            if saved_pub or saved_sub:
                remote_domain = resolve_remote_access_config(
                    public_base_url=saved_pub,
                    frp_subdomain=saved_sub,
                )["remote_domain"]
    local_domain = os.environ.get("PERFIENT_LOCAL_DOMAIN", "http://localhost").strip().rstrip("/") or "http://localhost"
    return remote_domain, local_domain


def _get_remote_access_summary(settings: Optional[dict] = None) -> Dict[str, Any]:
    saved_cfg = settings.get("remote_access_config", {}) if isinstance(settings, dict) else {}
    if not isinstance(saved_cfg, dict):
        saved_cfg = {}

    env_addr = os.environ.get("FRP_SERVER_ADDR", "").strip()
    env_port = os.environ.get("FRP_SERVER_PORT", "7000").strip() or "7000"
    env_sub = os.environ.get("FRP_SUBDOMAIN", "").strip()
    env_ssh = os.environ.get("FRP_SSH_REMOTE_PORT", "6000").strip() or "6000"
    env_pub = os.environ.get("PERFIENT_PUBLIC_BASE_URL", "").strip().rstrip("/")
    env_tok = os.environ.get("FRP_AUTH_TOKEN", "").strip()

    addr = str(saved_cfg.get("frp_server_addr") or env_addr).strip()
    port_raw = saved_cfg.get("frp_server_port", env_port)
    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        port = 7000
    sub = str(saved_cfg.get("frp_subdomain") or env_sub).strip()
    ssh_raw = saved_cfg.get("frp_ssh_remote_port", env_ssh)
    try:
        ssh_port = int(ssh_raw)
    except (TypeError, ValueError):
        ssh_port = 6000
    pub = str(saved_cfg.get("public_base_url") or env_pub).strip().rstrip("/")
    token_configured = bool(env_tok or saved_cfg.get("frp_auth_token_configured"))

    provider = str(saved_cfg.get("provider") or "").strip().lower()
    if not provider and addr:
        provider = "own"
    configured = bool(addr and (provider == "own" or not provider))

    return {
        "configured": configured,
        "provider": provider,
        "public_base_url": pub,
        "frp_server_addr": addr,
        "frp_server_port": port,
        "frp_subdomain": sub,
        "frp_ssh_remote_port": ssh_port,
        "frp_auth_token_configured": token_configured,
    }


def _persist_remote_access_env(updates: Dict[str, str]) -> None:
    """Apply remote access variables in-process and update an existing writable .env if present."""
    clean_updates = {k: str(v).replace("\r", "").replace("\n", "").strip() for k, v in updates.items()}
    for k, v in clean_updates.items():
        os.environ[k] = v

    repo_root = Path(__file__).resolve().parents[2]
    for candidate in (repo_root / ".env", Path("/app/.env")):
        if not candidate.is_file():
            continue
        try:
            lines = candidate.read_text(encoding="utf-8").splitlines()
            seen: set[str] = set()
            new_lines: List[str] = []
            for line in lines:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in line:
                    new_lines.append(line)
                    continue
                key = line.split("=", 1)[0].strip()
                if key in clean_updates:
                    new_lines.append(f"{key}={clean_updates[key]}")
                    seen.add(key)
                else:
                    new_lines.append(line)
            for key, val in clean_updates.items():
                if key not in seen:
                    new_lines.append(f"{key}={val}")
            candidate.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
            break
        except OSError as exc:
            logger.debug("Could not update %s: %s", candidate, exc)


@router.get("/tunnel")
def get_device_tunnel_endpoint(user: str = Depends(get_current_session_user)):
    """Return status of remote cloud tunnel and access endpoints."""
    settings = server._load_box_settings()
    device_access = settings.get("device_access", True) is not False
    tunnel_info = server._get_device_access_tunnel_status()
    is_running = tunnel_info.get("tunnel_active", False)
    remote_domain, local_domain = _get_device_access_domains(settings)
    summary = _get_remote_access_summary(settings)
    return {
        "ok": True,
        "device_access": device_access,
        "tunnel_active": is_running,
        "status": tunnel_info.get("status", "running" if is_running else "stopped"),
        "remote_domain": remote_domain,
        "local_domain": local_domain,
        "remote_configured": summary["configured"],
        "remote_provider": summary["provider"],
        "remote_config": summary,
    }


@router.post("/tunnel")
def update_device_tunnel_endpoint(req: DeviceTunnelUpdateRequest, user: str = Depends(get_current_session_user)):
    """Enable or disable remote cloud tunnel (Device Access)."""
    settings = server._load_box_settings()
    settings["device_access"] = bool(req.enabled)
    server._save_box_settings(settings)
    res = server._apply_device_access_tunnel(bool(req.enabled))
    remote_domain, local_domain = _get_device_access_domains(settings)
    summary = _get_remote_access_summary(settings)
    return {
        "ok": True,
        "device_access": req.enabled,
        "tunnel_active": res.get("tunnel_active", req.enabled),
        "status": res.get("status", "running" if req.enabled else "stopped"),
        "remote_domain": remote_domain,
        "local_domain": local_domain,
        "remote_configured": summary["configured"],
        "remote_provider": summary["provider"],
        "remote_config": summary,
        "message": "Remote access tunnel enabled." if req.enabled else "Remote access tunnel disabled. Device isolated to local network."
    }


@router.post("/tunnel/configure")
def configure_device_tunnel_server(
    req: DeviceRemoteAccessConfigRequest,
    user: str = Depends(get_current_session_user),
):
    """Configure remote access using the user's own FRP server or request Perfient Server provisioning."""
    provider = (req.provider or "").strip().lower()
    if provider not in {"own", "custom", "perfient"}:
        raise HTTPException(status_code=400, detail="Provider must be 'own' or 'perfient'.")

    settings = server._load_box_settings()
    if provider == "perfient":
        settings["remote_access_config"] = {"provider": "perfient"}
        server._save_box_settings(settings)
        remote_domain, local_domain = _get_device_access_domains(settings)
        summary = _get_remote_access_summary(settings)
        return {
            "ok": True,
            "provider": "perfient",
            "remote_configured": False,
            "contact_required": True,
            "remote_domain": remote_domain,
            "local_domain": local_domain,
            "remote_provider": "perfient",
            "remote_config": summary,
            "message": "Perfient Server remote access is managed by Perfient. Please contact the Perfient team to provision your managed tunnel credentials.",
        }

    addr = (req.frp_server_addr or "").strip()
    if not addr:
        raise HTTPException(status_code=400, detail="FRP server address is required for Own Server setup.")
    if not (1 <= int(req.frp_server_port) <= 65535):
        raise HTTPException(status_code=400, detail="FRP server port must be between 1 and 65535.")
    if not (1 <= int(req.frp_ssh_remote_port) <= 65535):
        raise HTTPException(status_code=400, detail="FRP SSH remote port must be between 1 and 65535.")

    existing_token = os.environ.get("FRP_AUTH_TOKEN", "").strip()
    existing_cfg = settings.get("remote_access_config") if isinstance(settings.get("remote_access_config"), dict) else {}
    token = (req.frp_auth_token or "").strip() or existing_token
    if not token and not existing_cfg.get("frp_auth_token_configured"):
        raise HTTPException(status_code=400, detail="FRP auth token is required for Own Server setup.")

    pub_url = (req.public_base_url or "").strip().rstrip("/")
    if pub_url:
        parsed_pub = urlparse(pub_url)
        if parsed_pub.scheme not in {"http", "https"} or not parsed_pub.netloc:
            raise HTTPException(status_code=400, detail="Public base URL must be a valid http:// or https:// URL.")

    subdomain = (req.frp_subdomain or "").strip().lower()
    if subdomain and not _SUBDOMAIN_LABEL_RE.fullmatch(subdomain):
        raise HTTPException(status_code=400, detail="Subdomain may only contain lowercase letters, digits, and hyphens.")

    if not subdomain and pub_url:
        host = (urlparse(pub_url).hostname or "").strip().lower()
        base_dom = resolve_remote_access_config()["custom_app_domain"]
        if host and base_dom and host.endswith(f".{base_dom}"):
            prefix = host[: -len(base_dom) - 1]
            if "." not in prefix and _SUBDOMAIN_LABEL_RE.fullmatch(prefix):
                subdomain = prefix

    resolved = resolve_remote_access_config(
        public_base_url=pub_url,
        frp_subdomain=subdomain,
    )
    effective_public_url = resolved["remote_domain"] or pub_url

    settings["remote_access_config"] = {
        "provider": "own",
        "public_base_url": effective_public_url,
        "frp_server_addr": addr,
        "frp_server_port": int(req.frp_server_port),
        "frp_subdomain": subdomain,
        "frp_ssh_remote_port": int(req.frp_ssh_remote_port),
        "frp_auth_token_configured": True,
    }
    settings["device_access"] = True
    server._save_box_settings(settings)

    env_updates = {
        "PERFIENT_PUBLIC_BASE_URL": effective_public_url,
        "FRP_SERVER_ADDR": addr,
        "FRP_SERVER_PORT": str(int(req.frp_server_port)),
        "FRP_SUBDOMAIN": subdomain,
        "FRP_SSH_REMOTE_PORT": str(int(req.frp_ssh_remote_port)),
    }
    if token:
        env_updates["FRP_AUTH_TOKEN"] = token
    _persist_remote_access_env(env_updates)

    tunnel_res = server._apply_device_access_tunnel(True)
    remote_domain, local_domain = _get_device_access_domains(settings)
    summary = _get_remote_access_summary(settings)
    return {
        "ok": True,
        "provider": "own",
        "device_access": True,
        "remote_configured": True,
        "contact_required": False,
        "tunnel_active": tunnel_res.get("tunnel_active", True),
        "status": tunnel_res.get("status", "running"),
        "remote_domain": remote_domain,
        "local_domain": local_domain,
        "remote_provider": "own",
        "remote_config": summary,
        "message": "Own remote server configuration saved and tunnel enabled.",
    }


def _run_host_cmd(cmd: Union[List[str], str], timeout: int = 10) -> Tuple[int, str, str]:
    """Execute a network command directly on the host system or container environment.
    Priority 1: Enter host namespaces via container's /usr/bin/nsenter (/host-proc/1/ns/*).
    Priority 2: Privileged container with pid_mode=host & network_mode=host running nsenter -t 1.
    Priority 3: Direct subprocess with DBUS_SYSTEM_BUS_ADDRESS.
    Returns (returncode, stdout, stderr).
    """
    cmd_str = cmd if isinstance(cmd, str) else " ".join(shlex.quote(c) for c in cmd)
    cmd_list = shlex.split(cmd) if isinstance(cmd, str) else cmd
    host_cmd = f"cd / 2>/dev/null || true; export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH; {cmd_str}"

    # Priority 1: Enter host network & mount namespaces using the container's own nsenter binary.
    # IMPORTANT:
    # 1. Never invoke /host-root/usr/bin/nsenter before entering the host mount namespace,
    #    because the host binary is linked against host glibc and fails with GLIBC_2.38 not found inside Debian container.
    # 2. Never pass --pid=/host-proc/1/ns/pid from a child PID namespace (Linux kernel pidns_install returns -EINVAL
    #    when attempting setns into an ancestor PID namespace, which previously caused Priority 1 to fail and fall back
    #    to Priority 2 temporary container where remove=True SIGKILLed background daemons like wpa_supplicant and dnsmasq!).
    nsenter_bin = None
    for np in ["/usr/bin/nsenter", "/bin/nsenter", "nsenter"]:
        if shutil.which(np) or (os.path.isfile(np) and os.access(np, os.X_OK)):
            nsenter_bin = shutil.which(np) or np
            break

    if nsenter_bin and os.path.exists("/host-proc/1/ns/net"):
        try:
            ns_args = [
                nsenter_bin,
                "--net=/host-proc/1/ns/net",
                "--mount=/host-proc/1/ns/mnt",
            ]
            try:
                if (
                    os.path.exists("/host-proc/1/ns/pid")
                    and os.path.exists("/proc/self/ns/pid")
                    and os.readlink("/proc/self/ns/pid") == os.readlink("/host-proc/1/ns/pid")
                ):
                    ns_args.append("--pid=/host-proc/1/ns/pid")
            except Exception:
                pass
            if os.path.exists("/host-proc/1/ns/ipc"):
                ns_args.append("--ipc=/host-proc/1/ns/ipc")
            if os.path.exists("/host-proc/1/ns/uts"):
                ns_args.append("--uts=/host-proc/1/ns/uts")
            ns_args.extend([
                "--",
                "sh", "-c", host_cmd
            ])
            cproc = subprocess.run(ns_args, capture_output=True, text=True, timeout=timeout)
            if cproc.returncode == 0 or (
                "nsenter:" not in cproc.stderr
                and "GLIBC_" not in cproc.stderr
                and "cannot open /host-proc" not in cproc.stderr
                and "reassociate to namespace" not in cproc.stderr
            ):
                return cproc.returncode, cproc.stdout, cproc.stderr
        except subprocess.TimeoutExpired:
            return 124, "", "Command timed out"
        except Exception as exc:
            logger.debug(f"nsenter execution error: {exc}")

    # Priority 2: If Docker socket is mounted, execute via privileged container in host PID & network namespaces
    if os.path.exists("/var/run/docker.sock"):
        try:
            import docker
            client = docker.from_env(timeout=max(timeout + 10, 30))
            target_img = None
            try:
                c = client.containers.get("core_os_backend")
                if c and c.image:
                    target_img = c.image.id
            except Exception:
                pass
            if not target_img:
                try:
                    for img in client.images.list():
                        if img.tags:
                            for t in img.tags:
                                if "core-os" in t or "core_os" in t or "perfient" in t:
                                    target_img = t
                                    break
                            if target_img:
                                break
                        elif img.id:
                            target_img = img.id
                            break
                except Exception:
                    pass

            if target_img:
                try:
                    res_bytes = client.containers.run(
                        target_img,
                        ["nsenter", "-t", "1", "-m", "-u", "-i", "-n", "-p", "--", "sh", "-c", host_cmd],
                        privileged=True,
                        pid_mode="host",
                        network_mode="host",
                        detach=False,
                        remove=True,
                    )
                    out = res_bytes.decode("utf-8", errors="ignore") if isinstance(res_bytes, bytes) else str(res_bytes)
                    client.close()
                    return 0, out, ""
                except Exception as exc:
                    client.close()
                    err_str = str(exc)
                    exit_code = getattr(exc, "exit_status", 1)
                    stderr = getattr(exc, "stderr", None)
                    if stderr and isinstance(stderr, bytes):
                        err_str = stderr.decode("utf-8", errors="ignore")
                    elif hasattr(exc, "container") and exc.container:
                        try:
                            err_str = exc.container.logs().decode("utf-8", errors="ignore")
                        except Exception:
                            pass
                    if "nsenter:" not in err_str:
                        return exit_code, "", err_str
            else:
                client.close()
        except Exception:
            pass

    # Priority 3: Direct subprocess with host DBUS_SYSTEM_BUS_ADDRESS
    dbus_socket = None
    for sp in [
        "/var/run/dbus/system_bus_socket",
        "/run/dbus/system_bus_socket",
        f"{HOST_ROOT}/var/run/dbus/system_bus_socket",
        f"{HOST_ROOT}/run/dbus/system_bus_socket",
    ]:
        if os.path.exists(sp):
            dbus_socket = sp
            break

    sub_env = os.environ.copy()
    if dbus_socket:
        sub_env["DBUS_SYSTEM_BUS_ADDRESS"] = f"unix:path={dbus_socket}"
    sub_env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:" + sub_env.get("PATH", "")

    try:
        proc = subprocess.run(cmd_list, env=sub_env, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except Exception as exc:
        return 1, "", str(exc)


_VIRTUAL_IFACE_PREFIXES = (
    "docker", "br-", "veth", "virbr", "tailscale", "wg", "tun", "tap",
    "dummy", "lxc", "lxd", "incus", "podman", "cni", "flannel", "cali",
    "zt", "sit", "ip6tnl", "gre", "bond",
)


def _run_netns_cmd(cmd_args: List[str], timeout: int = 3) -> Tuple[int, str, str]:
    """Run a network command (e.g. iw, ip) in the host network namespace using container binaries."""
    if not cmd_args:
        return 1, "", "Empty command"
    nsenter_bin = None
    for np in ["/usr/bin/nsenter", "/bin/nsenter", "nsenter"]:
        found = shutil.which(np) or (np if (os.path.isfile(np) and os.access(np, os.X_OK)) else None)
        if found:
            nsenter_bin = found
            break

    if nsenter_bin and os.path.exists("/host-proc/1/ns/net") and shutil.which(cmd_args[0]):
        try:
            proc = subprocess.run(
                [nsenter_bin, "--net=/host-proc/1/ns/net", "--", *cmd_args],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if proc.returncode == 0 or "nsenter:" not in (proc.stderr or ""):
                return proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            return 124, "", "Command timed out"
        except Exception as exc:
            logger.debug(f"netns command error: {exc}")

    return _run_host_cmd(cmd_args, timeout=timeout)


def _is_in_isolated_container_netns() -> bool:
    """Return True when running inside a Docker container whose net namespace differs from host PID 1."""
    if not os.path.exists("/.dockerenv"):
        return False
    try:
        if os.path.exists("/proc/self/ns/net") and os.path.exists("/host-proc/1/ns/net"):
            return os.readlink("/proc/self/ns/net") != os.readlink("/host-proc/1/ns/net")
    except Exception:
        return True
    return True


def _has_host_appliance_mounts() -> bool:
    """Return True when running natively or inside an appliance container with host mounts."""
    if not os.path.exists("/.dockerenv"):
        return True
    return any(
        os.path.exists(p)
        for p in (
            "/host-proc/1/ns/net",
            "/host-sys/class/net",
            "/host-proc/1/root/sys/class/net",
            f"{HOST_ROOT}/sys/class/net",
        )
    )


def _is_virtual_interface(ifname: str, net_dir: Optional[str] = None) -> bool:
    """Return True for loopback, bridges, veths, tunnels, VPNs, and Linux sysfs virtual net devices."""
    if not ifname or ifname == "lo" or ifname.startswith(_VIRTUAL_IFACE_PREFIXES):
        return True
    if net_dir:
        try:
            if_path = os.path.join(net_dir, ifname)
            if os.path.islink(if_path):
                real_p = os.path.realpath(if_path).replace("\\", "/")
                if "/devices/virtual/net/" in real_p:
                    return True
            sys_root = os.path.dirname(os.path.dirname(net_dir))
            if sys_root and os.path.exists(os.path.join(sys_root, "devices", "virtual", "net", ifname)):
                return True
        except Exception:
            pass
    return False


def _get_host_sys_net_dir() -> Optional[str]:
    """Return the sysfs /sys/class/net directory belonging to the physical host OS (never container eth0)."""
    candidates = ["/host-sys/class/net", "/host-proc/1/root/sys/class/net", f"{HOST_ROOT}/sys/class/net"]
    if not _is_in_isolated_container_netns():
        candidates.append("/sys/class/net")
    for nd in candidates:
        if os.path.isdir(nd):
            entries = [e for e in os.listdir(nd) if not _is_virtual_interface(e, nd)]
            if entries:
                return nd
    return None


def _get_host_route_file() -> Optional[str]:
    """Return the procfs /proc/1/net/route file belonging to the physical host OS (never container route table).
    Note: /host-proc/net is a kernel symlink to self/net (the container's network namespace!), so /host-proc/1/net/route must be used.
    """
    candidates = ["/host-proc/1/net/route", "/host-proc/1/root/proc/1/net/route", f"{HOST_ROOT}/proc/1/net/route"]
    if not _is_in_isolated_container_netns():
        candidates.append("/proc/1/net/route")
    for rpath in candidates:
        if os.path.isfile(rpath):
            return rpath
    return None


def _get_host_wifi_profiles():
    """Extract saved/configured Wi-Fi networks from host NetworkManager connection profiles."""
    profiles = []
    dirs_to_check = [
        "/host-proc/1/root/etc/NetworkManager/system-connections",
        f"{HOST_ROOT}/etc/NetworkManager/system-connections",
        "/etc/NetworkManager/system-connections",
    ]
    for d in dirs_to_check:
        if not os.path.isdir(d):
            continue
        try:
            for fname in os.listdir(d):
                fpath = os.path.join(d, fname)
                if not os.path.isfile(fpath):
                    continue
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                    if "[wifi]" not in content and "type=wifi" not in content and "802-11-wireless" not in content:
                        continue
                    ssid = ""
                    sec = "WPA2/WPA3"
                    ts = 0
                    for line in content.splitlines():
                        line = line.strip()
                        if line.startswith("ssid=") and not ssid:
                            ssid = line.split("=", 1)[1].strip()
                        elif line.startswith("id=") and not ssid:
                            val = line.split("=", 1)[1].strip()
                            if not val.lower().startswith(("wired", "ethernet", "lo")):
                                ssid = val
                        elif line.startswith("timestamp="):
                            try:
                                ts = int(line.split("=", 1)[1].strip())
                            except Exception:
                                pass
                        elif line.startswith("key-mgmt="):
                            km = line.split("=", 1)[1].strip()
                            sec = "WPA3-SAE" if "sae" in km.lower() else ("WPA2/WPA3" if "wpa" in km.lower() else km)
                    if ssid:
                        profiles.append({"ssid": ssid, "timestamp": ts, "security": sec})
                except Exception:
                    pass
        except Exception:
            pass
    seen = {}
    for p in profiles:
        s = p["ssid"]
        if s not in seen or p["timestamp"] > seen[s]["timestamp"]:
            seen[s] = p
    sorted_profiles = sorted(seen.values(), key=lambda x: x["timestamp"], reverse=True)
    return sorted_profiles


def _get_host_netplan_wifis():
    """Extract Wi-Fi access points configured in netplan YAML files."""
    wifis = []
    for d in ["/host-proc/1/root/etc/netplan", f"{HOST_ROOT}/etc/netplan", "/etc/netplan"]:
        if not os.path.isdir(d):
            continue
        try:
            for fname in os.listdir(d):
                if not (fname.endswith(".yaml") or fname.endswith(".yml")):
                    continue
                fpath = os.path.join(d, fname)
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        lines = f.readlines()
                    in_aps = False
                    for line in lines:
                        stripped = line.strip()
                        if "access-points:" in stripped:
                            in_aps = True
                            continue
                        if in_aps:
                            if stripped and stripped.endswith(":") and not stripped.startswith(("password", "auth", "mode")):
                                ssid = stripped[:-1].strip("\"' ")
                                if ssid and ssid not in wifis:
                                    wifis.append(ssid)
                            elif line and not line.startswith(" ") and not line.startswith("\t"):
                                in_aps = False
                except Exception:
                    pass
        except Exception:
            pass
    return wifis


def _get_host_leases_and_ips():
    """Extract real host IP, gateway, and SSID from systemd-networkd / NetworkManager / dhcp leases."""
    results = []
    lease_dirs = [
        "/host-proc/1/root/run/systemd/netif/leases",
        f"{HOST_ROOT}/run/systemd/netif/leases",
        "/run/systemd/netif/leases",
        "/host-proc/1/root/var/lib/NetworkManager",
        f"{HOST_ROOT}/var/lib/NetworkManager",
        "/var/lib/NetworkManager",
        "/host-proc/1/root/var/lib/dhcp",
        f"{HOST_ROOT}/var/lib/dhcp",
        "/var/lib/dhcp",
    ]
    for d in lease_dirs:
        if not os.path.isdir(d):
            continue
        try:
            for fname in os.listdir(d):
                fpath = os.path.join(d, fname)
                if not os.path.isfile(fpath):
                    continue
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                    ip = None
                    gw = None
                    ssid = None
                    for line in content.splitlines():
                        line = line.strip()
                        if line.startswith(("ADDRESS=", "fixed-address ")):
                            val = line.split("=", 1)[-1].strip(" ;\"") if "=" in line else line.split()[-1].strip(" ;\"")
                            if val and not val.startswith(("172.17.", "172.18.", "172.26.", "127.")):
                                ip = val
                        elif line.startswith(("ROUTER=", "routers ")):
                            gw = line.split("=", 1)[-1].strip(" ;\"") if "=" in line else line.split()[-1].strip(" ;\"")
                        elif line.startswith("SSID="):
                            ssid = line.split("=", 1)[-1].strip(" ;\"")
                    if ip:
                        results.append({"ip": ip, "gateway": gw, "ssid": ssid})
                except Exception:
                    pass
        except Exception:
            pass
    return results


def _get_network_info():
    """Detect real local IP, hostname, MAC address, gateway and active host interfaces."""
    hostname = socket.gethostname()

    # 1. Scan host physical network interfaces from sysfs
    active_net_dir = _get_host_sys_net_dir()

    interfaces = []
    active_iface = None
    active_mac = None
    is_wifi = False
    iface_speed = None

    if active_net_dir:
        try:
            for ifname in sorted(os.listdir(active_net_dir)):
                if _is_virtual_interface(ifname, active_net_dir):
                    continue
                if_path = os.path.join(active_net_dir, ifname)

                operstate = "down"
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

                carrier = False
                try:
                    with open(os.path.join(if_path, "carrier"), "r", encoding="utf-8") as f:
                        carrier = (f.read().strip() == "1")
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

                if mac and mac != "00:00:00:00:00:00":
                    if_info = {
                        "name": ifname,
                        "mac": mac,
                        "operstate": operstate,
                        "carrier": carrier,
                        "is_wifi": wireless,
                        "speed": speed,
                    }
                    interfaces.append(if_info)
        except Exception as exc:
            logger.debug(f"Error enumerating host network interfaces: {exc}")

    # Prioritize interface that has an active physical link (carrier)
    active_carrier_ethernet = None
    for i in interfaces:
        if not i["is_wifi"] and i.get("carrier") and i["operstate"] == "up":
            active_carrier_ethernet = i
            break

    # 2. Host Wi-Fi SSID and Association discovery
    host_profiles = _get_host_wifi_profiles()
    netplan_wifis = _get_host_netplan_wifis()
    lease_info = _get_host_leases_and_ips()

    in_hotspot_transition = (time.time() < _HOTSPOT_TRANSITION_UNTIL)
    connected_ssid = None

    if not in_hotspot_transition:
        # Check real-time Wi-Fi association using nmcli or iw
        dbus_socket = None
        for p in [
            "/var/run/dbus/system_bus_socket",
            "/run/dbus/system_bus_socket",
            f"{HOST_ROOT}/var/run/dbus/system_bus_socket",
            f"{HOST_ROOT}/run/dbus/system_bus_socket",
        ]:
            if os.path.exists(p):
                dbus_socket = p
                break

        sub_env = os.environ.copy()
        if dbus_socket:
            sub_env["DBUS_SYSTEM_BUS_ADDRESS"] = f"unix:path={dbus_socket}"
        sub_env["PATH"] = sub_env.get("PATH", "") + ":/usr/bin:/bin:/usr/sbin:/sbin"

        if os.path.isdir("/run/NetworkManager") or os.path.isdir(f"{HOST_ROOT}/run/NetworkManager"):
            # 1. Query nmcli devices directly for actively connected Wi-Fi interface
            try:
                res = subprocess.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"], env=sub_env, capture_output=True, text=True, timeout=3)
                if res.returncode == 0 and res.stdout.strip():
                    for line in res.stdout.splitlines():
                        parts = re.split(r'(?<!\\):', line.strip())
                        parts = [p.replace(r'\:', ':').strip() for p in parts]
                        if len(parts) >= 4:
                            d_name = parts[0]
                            d_type = parts[1].lower()
                            d_state = parts[2].lower()
                            d_conn = parts[3]
                            if d_state == "connected" and (any(k in d_type for k in ["wifi", "wireless", "802-11"]) or d_name.startswith(("wl", "wlan"))):
                                if d_conn and d_conn != "--":
                                    connected_ssid = d_conn
                                    break
            except Exception:
                pass

            # 2. Query nmcli dev wifi for in-use beacon AP
            if not connected_ssid:
                for check_cmd in [["nmcli", "-t", "-f", "SSID,IN-USE", "dev", "wifi"]]:
                    try:
                        res = subprocess.run(check_cmd, env=sub_env, capture_output=True, text=True, timeout=3)
                        if res.returncode == 0 and res.stdout.strip():
                            for line in res.stdout.splitlines():
                                parts = line.strip().split(":")
                                if len(parts) >= 2 and parts[1].strip() == "*":
                                    if parts[0].strip():
                                        connected_ssid = parts[0].strip()
                                        break
                        if connected_ssid:
                            break
                    except Exception:
                        pass

        # If nmcli didn't report in-use, query iw, iwconfig, and wpa_cli on host
        if not connected_ssid:
            wifi_iface = next((i["name"] for i in interfaces if i["is_wifi"]), "wlan0")
            rc, iw_out, _ = _run_netns_cmd(["iw", "dev", wifi_iface, "link"], timeout=3)
            if rc == 0 and "SSID:" in iw_out:
                for line in iw_out.splitlines():
                    if "SSID:" in line:
                        s = line.split("SSID:", 1)[1].strip()
                        if s:
                            connected_ssid = s
                            break

            if not connected_ssid:
                rc, iwc_out, _ = _run_host_cmd(f"iwconfig {shlex.quote(wifi_iface)} 2>/dev/null", timeout=3)
                if rc == 0 and "ESSID:" in iwc_out:
                    for line in iwc_out.splitlines():
                        if "ESSID:" in line:
                            s = line.split("ESSID:", 1)[1].strip(' "')
                            if s and s != "off/any":
                                connected_ssid = s
                                break

            if not connected_ssid:
                rc, wpa_out, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(wifi_iface)} status 2>/dev/null", timeout=3)
                if rc == 0 and "wpa_state=COMPLETED" in wpa_out and "mode=AP" not in wpa_out:
                    for line in wpa_out.splitlines():
                        if line.startswith("ssid="):
                            s = line.split("=", 1)[1].strip()
                            if s and not s.startswith("Perfient_Setup_"):
                                connected_ssid = s
                                break

    # Check active wireless interface carrier/operstate + station wpa_supplicant configs / netplan / box_settings
    wifi_if_obj = next((i for i in interfaces if i["is_wifi"]), None)
    wifi_iface_name = wifi_if_obj["name"] if wifi_if_obj else "wlan0"
    hotspot_broadcasting_now = _is_hotspot_broadcasting(HOTSPOT_IFACE or wifi_iface_name)
    wifi_has_sta_link = bool(
        not in_hotspot_transition
        and wifi_if_obj
        and (wifi_if_obj.get("carrier") or wifi_if_obj.get("operstate") == "up")
        and not hotspot_broadcasting_now
    )

    if not connected_ssid and wifi_has_sta_link:
        # 1. Inspect host /etc/perfient_wpa_sta.conf and /run/netplan/wpa-<iface>.conf (via /host-proc/1/root/run) for ssid="..."
        for wconf in [
            "/host-proc/1/root/etc/perfient_wpa_sta.conf",
            f"{HOST_ROOT}/etc/perfient_wpa_sta.conf",
            "/etc/perfient_wpa_sta.conf",
            f"/host-proc/1/root/run/netplan/wpa-{wifi_iface_name}.conf",
            f"{HOST_ROOT}/run/netplan/wpa-{wifi_iface_name}.conf",
            f"/run/netplan/wpa-{wifi_iface_name}.conf",
        ]:
            try:
                if os.path.isfile(wconf):
                    with open(wconf, "r", encoding="utf-8", errors="ignore") as wf:
                        for wline in wf:
                            wline = wline.strip()
                            if wline.startswith("ssid="):
                                s = wline.split("=", 1)[1].strip().strip('"\'')
                                if s and not s.startswith("Perfient_Setup_"):
                                    connected_ssid = s
                                    break
                if connected_ssid:
                    break
            except Exception:
                pass

        # 2. Check box_settings saved Wi-Fi or netplan_wifis when physical wireless carrier is active
        if not connected_ssid:
            settings = server._load_box_settings()
            wifi_config = settings.get("wifi_network") or {}
            candidate_ssid = wifi_config.get("ssid") or os.environ.get("WIFI_SSID")
            if candidate_ssid:
                connected_ssid = candidate_ssid
            elif netplan_wifis:
                connected_ssid = netplan_wifis[0]
            elif host_profiles:
                connected_ssid = host_profiles[0].get("ssid")

    # Determine active interface honoring Priority 1: Working Ethernet -> Priority 2: Connected Wi-Fi
    default_routes = {} if in_hotspot_transition else _get_default_route_ifaces()
    eth_ips = (
        _get_iface_ipv4_addrs(active_carrier_ethernet["name"])
        if (active_carrier_ethernet and not in_hotspot_transition)
        else []
    )
    eth_working = bool(
        active_carrier_ethernet
        and not in_hotspot_transition
        and (active_carrier_ethernet["name"] in default_routes or bool(eth_ips))
    )

    if eth_working:
        active_iface = active_carrier_ethernet["name"]
        active_mac = active_carrier_ethernet["mac"]
        is_wifi = False
        iface_speed = active_carrier_ethernet.get("speed")
    elif connected_ssid:
        for i in interfaces:
            if i["is_wifi"]:
                active_iface = i["name"]
                active_mac = i["mac"]
                is_wifi = True
                iface_speed = i.get("speed")
                break
    elif active_carrier_ethernet:
        active_iface = active_carrier_ethernet["name"]
        active_mac = active_carrier_ethernet["mac"]
        is_wifi = False
        iface_speed = active_carrier_ethernet.get("speed")
    elif wifi_has_sta_link and wifi_if_obj:
        active_iface = wifi_if_obj["name"]
        active_mac = wifi_if_obj["mac"]
        is_wifi = True
        iface_speed = wifi_if_obj.get("speed")
    else:
        # No carrier on Ethernet and no Wi-Fi association -> Disconnected
        if interfaces:
            # Pick first wireless or first interface for informational MAC
            chosen = next((i for i in interfaces if i["is_wifi"]), interfaces[0])
            active_iface = chosen["name"]
            active_mac = chosen["mac"]
            is_wifi = chosen["is_wifi"]
            iface_speed = chosen.get("speed")

    # 3. Real Gateway & Host IP detection
    gateway = None
    real_ip = None

    if eth_working and active_carrier_ethernet:
        if eth_ips:
            real_ip = eth_ips[0]
        eth_gw = default_routes.get(active_carrier_ethernet["name"])
        if eth_gw:
            gateway = eth_gw
    elif connected_ssid and active_iface and not in_hotspot_transition:
        wifi_ips = _get_iface_ipv4_addrs(active_iface)
        if wifi_ips:
            real_ip = wifi_ips[0]
        wifi_gw = default_routes.get(active_iface)
        if wifi_gw:
            gateway = wifi_gw

    if not real_ip and lease_info and not in_hotspot_transition:
        for l in lease_info:
            if l.get("ip") and not l["ip"].startswith(("172.17.", "172.18.", "172.26.", "127.")):
                real_ip = l["ip"]
                if l.get("gateway") and not gateway:
                    gateway = l["gateway"]
                break

    host_route_file = _get_host_route_file()
    if host_route_file and not in_hotspot_transition:
        try:
            with open(host_route_file, "r", encoding="utf-8") as f:
                for line in f:
                    fields = line.strip().split()
                    if len(fields) >= 3 and fields[1] == "00000000":
                        gw_hex = fields[2]
                        gw_bytes = [int(gw_hex[i:i+2], 16) for i in (6, 4, 2, 0)]
                        gw_ip = ".".join(map(str, gw_bytes))
                        if gw_ip != "0.0.0.0" and not gw_ip.startswith("172.") and not gateway:
                            gateway = gw_ip
                            break
        except Exception:
            pass

    # Discover host IP via host ip route get if available
    if not real_ip and not in_hotspot_transition:
        try:
            rc, r_out, _ = _run_netns_cmd(["ip", "-4", "route", "get", "1.1.1.1"], timeout=2)
            if rc == 0 and r_out.strip():
                parts = r_out.split()
                if "src" in parts:
                    idx = parts.index("src")
                    if idx + 1 < len(parts):
                        cand = parts[idx + 1]
                        if not cand.startswith(("172.", "127.", "192.168.8.")):
                            real_ip = cand
                if "via" in parts and not gateway:
                    idx = parts.index("via")
                    if idx + 1 < len(parts):
                        gateway = parts[idx + 1]
        except Exception:
            pass

    if not real_ip:
        real_ip = "192.168.8.1" if in_hotspot_transition else "127.0.0.1"

    if not gateway:
        gateway = "--"
    if not active_iface:
        active_iface = "wlan0" if connected_ssid else "eth0"
    if not active_mac:
        import hashlib
        h = hashlib.md5(hostname.encode()).hexdigest()
        active_mac = f"02:{h[0:2]}:{h[2:4]}:{h[4:6]}:{h[6:8]}:{h[8:10]}"

    is_ap_active_now = bool(HOTSPOT_ACTIVE or hotspot_broadcasting_now)
    is_network_online = (not in_hotspot_transition) and _is_network_connected(is_ap_active=is_ap_active_now) and real_ip not in ("127.0.0.1", "192.168.8.1", None)

    hotspot_is_broadcasting = bool(
        in_hotspot_transition
        or hotspot_broadcasting_now
    )

    if eth_working and is_network_online:
        base_eth = "2.5GbE Ethernet" if (iface_speed and iface_speed >= 2500) else "Ethernet (LAN)"
        conn_type = f"{base_eth} (Hotspot Active)" if hotspot_is_broadcasting else base_eth
    elif connected_ssid and not hotspot_is_broadcasting:
        conn_type = "Wi-Fi"
    elif hotspot_is_broadcasting:
        conn_type = "Setup Hotspot Active"
        is_network_online = True
    else:
        conn_type = "Disconnected"
        is_network_online = False

    status_str = "online" if is_network_online else "offline"

    has_wifi_hw = bool(
        any(i.get("is_wifi") for i in interfaces)
        or os.path.exists(f"{HOST_ROOT}/sys/class/net/wlan0")
        or os.path.exists("/sys/class/net/wlan0")
        or host_profiles
        or netplan_wifis
    )
    if not has_wifi_hw:
        try:
            has_wifi_hw = bool(_find_wifi_interface(allow_fallback=False))
        except TypeError:
            pass

    return {
        "hostname": hostname,
        "ip_address": real_ip,
        "interface": active_iface,
        "connection_type": conn_type,
        "connected_ssid": connected_ssid,
        "mac_address": active_mac,
        "gateway": gateway,
        "status": status_str,
        "speed_mbps": iface_speed,
        "is_wifi_supported": has_wifi_hw,
        "hotspot_active": hotspot_is_broadcasting,
        "hotspot_ssid": (HOTSPOT_SSID or _get_hotspot_ssid()) if hotspot_is_broadcasting else None,
        "hotspot_error": _LAST_HOTSPOT_ERROR or None,
        "hotspot_expires_at": HOTSPOT_MANUAL_EXPIRES_AT if (hotspot_is_broadcasting and HOTSPOT_MANUAL_EXPIRES_AT > time.time()) else None,
        "hotspot_remaining_seconds": max(0, int(HOTSPOT_MANUAL_EXPIRES_AT - time.time())) if (hotspot_is_broadcasting and HOTSPOT_MANUAL_EXPIRES_AT > time.time()) else None,
        "hotspot_fallback_ssid": (_HOTSPOT_PREVIOUS_WIFI or {}).get("ssid") if (hotspot_is_broadcasting and _HOTSPOT_PREVIOUS_WIFI) else None,
    }


@router.get("/network")
def get_device_network(user: str = Depends(get_current_session_user)):
    """Return active network configuration and Wi-Fi connection info."""
    return _get_network_info()


def _parse_iw_scan_output(text: str) -> List[Dict[str, Any]]:
    """Parse output of 'iw dev <iface> scan'."""
    items = []
    if not text:
        return items
    cur_bss: Dict[str, Any] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if raw_line.startswith("BSS "):
            if cur_bss.get("ssid"):
                items.append(cur_bss)
            cur_bss = {"ssid": "", "signal": 70, "security": "Open", "connected": False}
        elif line.startswith("SSID:"):
            ssid = line.split("SSID:", 1)[1].strip()
            if ssid and "\\x00" not in ssid:
                cur_bss["ssid"] = ssid
        elif line.startswith("signal:"):
            try:
                sig_val = float(line.split("signal:", 1)[1].split("dBm")[0].strip())
                cur_bss["signal"] = max(10, min(100, int(2 * (sig_val + 100))))
            except Exception:
                pass
        elif "RSN:" in line or "WPA:" in line or "WPA2" in line or "Authentication suites: PSK" in line or "AKMs: " in line:
            if "SAE" in line or "WPA3" in line:
                cur_bss["security"] = "WPA3"
            elif cur_bss.get("security") != "WPA3":
                cur_bss["security"] = "WPA2"
        elif "WEP" in line and cur_bss.get("security") == "Open":
            cur_bss["security"] = "WEP"
        elif "associated" in line.lower():
            cur_bss["connected"] = True

    if cur_bss.get("ssid"):
        items.append(cur_bss)
    return items


def _parse_iwlist_scan_output(text: str) -> List[Dict[str, Any]]:
    """Parse output of 'iwlist <iface> scanning'."""
    items = []
    if not text:
        return items
    cur_cell: Dict[str, Any] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if "Cell " in line and "- Address:" in line:
            if cur_cell.get("ssid"):
                items.append(cur_cell)
            cur_cell = {"ssid": "", "signal": 70, "security": "Open", "connected": False}
        elif line.startswith("ESSID:"):
            ssid = line.split("ESSID:", 1)[1].strip('" ')
            if ssid and "\\x00" not in ssid:
                cur_cell["ssid"] = ssid
        elif "Signal level=" in line or "Signal level:" in line:
            try:
                part = line.split("Signal level=", 1)[-1] if "Signal level=" in line else line.split("Signal level:", 1)[-1]
                if "dBm" in part:
                    sig_val = float(part.split("dBm")[0].strip())
                    cur_cell["signal"] = max(10, min(100, int(2 * (sig_val + 100))))
                elif "/" in part:
                    num, den = part.split()[0].split("/")
                    cur_cell["signal"] = max(10, min(100, int((float(num) / float(den)) * 100)))
            except Exception:
                pass
        elif "IEEE 802.11i/WPA2" in line or "WPA2 Version 1" in line:
            cur_cell["security"] = "WPA2"
        elif "WPA Version 1" in line and cur_cell.get("security") == "Open":
            cur_cell["security"] = "WPA"
        elif "Encryption key:on" in line and cur_cell.get("security") == "Open":
            cur_cell["security"] = "WEP"

    if cur_cell.get("ssid"):
        items.append(cur_cell)
    return items


def _scan_wifi_networks_internal():
    """Scan for available Wi-Fi networks using real appliance wireless interfaces."""
    global _CACHED_WIFI_SCAN_RESULTS
    scanned_list = []
    scan_errors = []

    wifi_iface = _find_wifi_interface() or "wlan0"
    hotspot_busy = (
        time.time() < _HOTSPOT_TRANSITION_UNTIL
        or (HOTSPOT_ACTIVE and _is_hotspot_broadcasting(wifi_iface))
    )

    def _parse_nmcli_output(text: str):
        items = []
        if not text:
            return items
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = re.split(r'(?<!\\):', line)
            parts = [p.replace(r'\:', ':').strip() for p in parts]
            ssid = parts[0] if len(parts) > 0 else ""
            if not ssid or ssid == "--":
                continue
            sig = 80
            if len(parts) > 1 and parts[1].isdigit():
                sig = int(parts[1])
            sec = parts[2] if len(parts) > 2 and parts[2] else "Open"
            conn = (len(parts) > 3 and parts[3].strip() == "*")
            items.append({
                "ssid": ssid,
                "signal": sig,
                "security": sec,
                "connected": conn,
            })
        return items

    # 0. Ensure wireless tooling (iw, hostapd) is present
    _ensure_hotspot_tools()

    # If the adapter is transitioning into or actively broadcasting the Setup Hotspot,
    # do NOT reset the interface or spawn station wpa_supplicant (which would tear down the AP).
    if hotspot_busy and _CACHED_WIFI_SCAN_RESULTS:
        for item in _CACHED_WIFI_SCAN_RESULTS:
            cloned = dict(item)
            cloned["connected"] = False
            scanned_list.append(cloned)
    else:
        # 1. Unblock radio and bring interface link up for scanning
        if not hotspot_busy:
            _run_host_cmd(f"rfkill unblock wifi 2>/dev/null; rfkill unblock all 2>/dev/null; ip link set dev {shlex.quote(wifi_iface)} up 2>/dev/null || true", timeout=4)

        # Check if nmcli exists on the host/container
        has_nmcli_rc, _, _ = _run_host_cmd("which nmcli", timeout=3)
        has_nmcli = (has_nmcli_rc == 0)

        # 2. Primary Method 1: Linux native 'iw dev <iface> scan' on host
        rc, stdout, stderr = _run_host_cmd(f"iw dev {shlex.quote(wifi_iface)} scan 2>/dev/null", timeout=12)
        if rc == 0 and stdout.strip():
            scanned_list.extend(_parse_iw_scan_output(stdout))

        # 3. Primary Method 2: 'iwlist <iface> scanning' on host
        if not scanned_list:
            rc, stdout, stderr = _run_host_cmd(f"iwlist {shlex.quote(wifi_iface)} scanning 2>/dev/null", timeout=10)
            if rc == 0 and stdout.strip():
                scanned_list.extend(_parse_iwlist_scan_output(stdout))

        # 4. If nmcli is available, use nmcli scan with --rescan yes
        if has_nmcli and not scanned_list and not hotspot_busy:
            _run_host_cmd(f"nmcli radio wifi on 2>/dev/null; nmcli dev set {shlex.quote(wifi_iface)} managed yes 2>/dev/null || true", timeout=3)
            rc, stdout, stderr = _run_host_cmd(
                ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY,IN-USE", "dev", "wifi", "list", "--rescan", "yes"],
                timeout=12
            )
            if rc == 0 and stdout.strip():
                scanned_list.extend(_parse_nmcli_output(stdout))

            # If empty, try reading current cache with --rescan no
            if not scanned_list:
                rc, stdout, stderr = _run_host_cmd(
                    ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY,IN-USE", "dev", "wifi", "list", "--rescan", "no"],
                    timeout=5
                )
                if rc == 0 and stdout.strip():
                    scanned_list.extend(_parse_nmcli_output(stdout))

        # 5. Host native wpa_cli + wpa_supplicant scan (works on Ubuntu Server without iw/nmcli)
        if not scanned_list and not hotspot_busy:
            try:
                # Ensure a wpa_supplicant control socket exists on the host for wifi_iface
                sock_check_rc, _, _ = _run_host_cmd(
                    f"test -e /var/run/wpa_supplicant/{shlex.quote(wifi_iface)} -o -e /run/wpa_supplicant/{shlex.quote(wifi_iface)}",
                    timeout=3,
                )
                if sock_check_rc != 0:
                    scan_wpa_conf = "ctrl_interface=/var/run/wpa_supplicant\nap_scan=1\n"
                    for cpath in ["/host-proc/1/root/etc/perfient_wpa_scan.conf", f"{HOST_ROOT}/etc/perfient_wpa_scan.conf", "/etc/perfient_wpa_scan.conf"]:
                        try:
                            with open(cpath, "w", encoding="utf-8") as f:
                                f.write(scan_wpa_conf)
                        except Exception:
                            pass
                    _run_host_cmd(
                        f"ip link set dev {shlex.quote(wifi_iface)} up 2>/dev/null || true; "
                        f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(wifi_iface)} -c /etc/perfient_wpa_scan.conf >/dev/null 2>&1 </dev/null || true",
                        timeout=5,
                    )
                    time.sleep(1.0)

                _run_host_cmd(f"wpa_cli -i {shlex.quote(wifi_iface)} scan 2>/dev/null || true", timeout=4)
                time.sleep(2.0)
                wrc, wout, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(wifi_iface)} scan_results 2>/dev/null", timeout=5)
                if wrc == 0 and wout.strip():
                    for wline in wout.splitlines()[1:]:
                        cols = wline.split("\t")
                        if len(cols) >= 5 and cols[4].strip():
                            ssid = cols[4].strip()
                            if ssid.startswith("Perfient_Setup_"):
                                continue
                            try:
                                dbm = int(cols[2])
                                sig_pct = max(10, min(100, 2 * (dbm + 100)))
                            except Exception:
                                sig_pct = 75
                            flags = cols[3]
                            sec = "WPA3" if ("WPA3" in flags or "SAE" in flags) else ("WPA2" if "WPA2" in flags else ("WPA" if "WPA" in flags else ("WEP" if "WEP" in flags else "Open")))
                            scanned_list.append({
                                "ssid": ssid,
                                "signal": sig_pct,
                                "security": sec,
                                "connected": False,
                            })
            except Exception as exc:
                logger.debug(f"Host wpa_cli scan error: {exc}")

        # 6. Cache fresh scan results or use cached scan list when adapter is locked in AP beacon mode
        if scanned_list:
            _CACHED_WIFI_SCAN_RESULTS = list(scanned_list)
        elif _CACHED_WIFI_SCAN_RESULTS:
            scanned_list.extend(_CACHED_WIFI_SCAN_RESULTS)

    # Merge saved host Wi-Fi profiles and netplan SSIDs so configured networks are always visible
    net_info = _get_network_info()
    connected_ssid = None if hotspot_busy else net_info.get("connected_ssid")
    configured_profiles = [] if hotspot_busy else _get_host_wifi_profiles()
    netplan_wifis = [] if hotspot_busy else _get_host_netplan_wifis()

    for prof in configured_profiles:
        ssid = prof.get("ssid")
        if ssid:
            scanned_list.append({
                "ssid": ssid,
                "signal": 90 if ssid == connected_ssid else 75,
                "security": prof.get("security", "WPA2/WPA3"),
                "connected": (ssid == connected_ssid),
                "saved": True,
            })

    for ssid in netplan_wifis:
        if ssid:
            scanned_list.append({
                "ssid": ssid,
                "signal": 90 if ssid == connected_ssid else 70,
                "security": "WPA2/WPA3",
                "connected": (ssid == connected_ssid),
                "saved": True,
            })

    # Deduplicate by SSID keeping strongest signal
    seen = {}
    for item in scanned_list:
        ssid = item["ssid"]
        if not ssid:
            continue
        if ssid not in seen:
            seen[ssid] = dict(item)
            if hotspot_busy:
                seen[ssid]["connected"] = False
        else:
            if item.get("connected") and not hotspot_busy:
                seen[ssid]["connected"] = True
            if item.get("saved") and not hotspot_busy:
                seen[ssid]["saved"] = True
            if item["signal"] > seen[ssid]["signal"]:
                seen[ssid]["signal"] = item["signal"]

    final_list = sorted(seen.values(), key=lambda x: (x.get("connected", False), x["signal"]), reverse=True)
    has_wifi_hw = net_info.get("is_wifi_supported", False) or bool(final_list)

    if final_list:
        msg = f"Found {len(final_list)} wireless network(s)."
        return {
            "status": "success",
            "is_wifi_supported": True,
            "networks": final_list,
            "message": msg,
            "errors": scan_errors if scan_errors else None,
        }
    else:
        if scan_errors:
            err_diag = "; ".join(scan_errors)
            return {
                "status": "error" if not has_wifi_hw else "warning",
                "is_wifi_supported": has_wifi_hw,
                "networks": [],
                "message": f"No wireless networks found. Diagnostic details: {err_diag}",
                "errors": scan_errors,
            }
        else:
            if not has_wifi_hw and os.path.exists("/.dockerenv") and not _has_host_appliance_mounts():
                return {
                    "status": "warning",
                    "is_wifi_supported": False,
                    "networks": [],
                    "message": (
                        "Host Wi-Fi hardware is not accessible from this container "
                        "(missing /host-sys and /host-proc mounts). On Linux Perfient Box hardware, "
                        "start with '-f docker-compose.yml -f docker-compose.appliance.yml'."
                    ),
                }
            return {
                "status": "success",
                "is_wifi_supported": has_wifi_hw,
                "networks": [],
                "message": (
                    "No wireless networks in range. You can also join a hidden or manual network below." if has_wifi_hw else
                    "No Wi-Fi hardware detected. Appliance is operating via physical Ethernet (LAN)."
                ),
                "errors": [],
            }


# ==============================================================================
# Wireless Hotspot & Cable-Free Onboarding Subsystem
# ==============================================================================

HOTSPOT_LOCK = threading.Lock()
HOTSPOT_ACTIVE = False
HOTSPOT_MANUAL = False
HOTSPOT_SSID = None
HOTSPOT_PASSWORD = None
HOTSPOT_IFACE = None
_WATCHDOG_STARTED = False
_HOTSPOT_TRANSITION_UNTIL: float = 0.0
_WIFI_CONNECTING_UNTIL: float = 0.0
_CACHED_WIFI_SCAN_RESULTS: List[Dict[str, Any]] = []
_LAST_HOTSPOT_ERROR: str = ""
HOTSPOT_MANUAL_TIMEOUT_SECONDS: float = 300.0
HOTSPOT_MANUAL_EXPIRES_AT: float = 0.0
_HOTSPOT_PREVIOUS_WIFI: Optional[Dict[str, Any]] = None
_HOTSPOT_FALLBACK_TIMER: Optional[threading.Timer] = None
HOTSPOT_WIFI_PROBE_INTERVAL_SECONDS: float = 60.0
_LAST_CAPTIVE_ACTIVITY_AT: float = 0.0


def _get_box_short_name() -> str:
    """Derive clean, friendly box name (e.g. Perfient_Setup_A1B2 or Perfient_Setup_Node1)."""
    # 1. Try machine-id
    for mpath in [f"{HOST_ROOT}/etc/machine-id", "/etc/machine-id"]:
        try:
            if os.path.isfile(mpath):
                with open(mpath, "r", encoding="utf-8") as f:
                    mid = f.read().strip()
                    if mid:
                        return mid[:6].upper()
        except Exception:
            pass
    # 2. Hostname / platform node
    node = platform.node() or socket.gethostname() or "Box"
    # Clean node name
    clean_node = "".join(c for c in node if c.isalnum() or c in ("-", "_"))
    return clean_node[:8]


def _get_hotspot_ssid() -> str:
    short_name = _get_box_short_name()
    return f"Perfient_Setup_{short_name}"


def _get_core_docker_image() -> Optional[str]:
    """Return local Docker image id or tag for perfient-core-os."""
    if not os.path.exists("/var/run/docker.sock"):
        return None
    try:
        import docker
        client = docker.from_env(timeout=4)
        try:
            # 1. Try currently running core_os_backend container
            try:
                core_c = client.containers.get("core_os_backend")
                if core_c and core_c.image:
                    return core_c.image.id
            except Exception:
                pass
            # 2. Try known tags
            for tag in ["perfient-stack-perfient-core-os", "perfient-stack_perfient-core-os", "perfient-core-os:local"]:
                try:
                    img = client.images.get(tag)
                    if img:
                        return img.id
                except Exception:
                    pass
            # 3. Fallback to image with core-os in name or first image
            for img in client.images.list():
                if img.tags:
                    for t in img.tags:
                        if "core-os" in t or "core_os" in t or "perfient" in t:
                            return t
                    return img.tags[0]
                elif img.id:
                    return img.id
        finally:
            client.close()
    except Exception:
        pass
    return None


def _find_wifi_interface(allow_fallback: bool = True) -> Optional[str]:
    """Find the Wi-Fi 6E/wireless interface name on host."""
    # 1. Inspect host sysfs network class directory first (fast, zero-overhead)
    nd = _get_host_sys_net_dir()
    if nd and os.path.isdir(nd):
        for ifname in sorted(os.listdir(nd)):
            if _is_virtual_interface(ifname, nd):
                continue
            if ifname.startswith(("wl", "wlan")):
                return ifname
            if os.path.isdir(os.path.join(nd, ifname, "wireless")) or os.path.isdir(os.path.join(nd, ifname, "phy80211")):
                return ifname

    # 2. Query kernel nl80211 wireless interfaces via 'iw dev' on host
    try:
        rc, out, _ = _run_netns_cmd(["iw", "dev"], timeout=3)
        if rc == 0 and out.strip():
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("Interface "):
                    candidate = line.split("Interface ", 1)[1].strip()
                    if candidate:
                        return candidate
    except Exception:
        pass

    return "wlan0" if allow_fallback else None


def _is_hotspot_broadcasting(iface: Optional[str] = None) -> bool:
    """Verify if the host Wi-Fi adapter is actively broadcasting in AP mode.
    Requires an active AP daemon (wpa_supplicant with mode=AP & wpa_state=COMPLETED, or live hostapd / container AP)
    so a stale kernel 'type AP' left behind by a killed process with no running daemon never causes a false positive.
    """
    target_iface = iface or HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"

    # 1. Query host wpa_cli status first (authoritative when wpa_supplicant is used).
    # Require both mode=AP and wpa_state=COMPLETED.
    try:
        rc, out, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(target_iface)} status 2>/dev/null", timeout=3)
        if rc == 0 and out.strip():
            return ("mode=AP" in out and "wpa_state=COMPLETED" in out)
    except Exception:
        pass

    # 2. If wpa_cli did not respond, check if hostapd is actually running AND interface is in AP/Master mode
    try:
        h_rc, h_out, _ = _run_host_cmd("pgrep -x hostapd 2>/dev/null || pgrep -f '[h]ostapd.*perfient_hostapd' 2>/dev/null", timeout=2)
        if h_rc == 0 and h_out.strip():
            rc, out, _ = _run_netns_cmd(["iw", "dev", target_iface, "info"], timeout=2)
            if rc == 0 and "type AP" in out:
                return True
            rc, out, _ = _run_host_cmd(f"iwconfig {shlex.quote(target_iface)} 2>/dev/null", timeout=2)
            if rc == 0 and "Mode:Master" in out:
                return True
    except Exception:
        pass

    # 3. Query via running setup container in host network mode
    if os.path.exists("/var/run/docker.sock"):
        try:
            import docker
            client = docker.from_env(timeout=3)
            try:
                c = client.containers.get("perfient_setup_hostapd")
                c.reload()
                if c.status == "running":
                    logs = c.logs().decode("utf-8", errors="ignore")
                    if "AP-ENABLED" in logs or "mode=AP" in logs:
                        return True
                    rc_iw, out_iw, _ = _run_netns_cmd(["iw", "dev", target_iface, "info"], timeout=2)
                    if rc_iw == 0 and "type AP" in out_iw:
                        return True
            except Exception:
                pass
            finally:
                client.close()
        except Exception:
            pass

    return False


def _get_iface_ipv4_addrs(iface: str) -> List[str]:
    """Return non-loopback, non-link-local, non-hotspot IPv4 addresses on iface."""
    addrs: List[str] = []
    if not iface:
        return addrs
    try:
        ipc, ip_out, _ = _run_netns_cmd(["ip", "-4", "addr", "show", "dev", iface], timeout=2)
        if ipc == 0 and ip_out:
            for ip_addr in re.findall(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/", ip_out):
                if not ip_addr.startswith(("127.", "169.254.", "192.168.8.")):
                    addrs.append(ip_addr)
    except Exception:
        pass
    return addrs


def _get_default_route_ifaces() -> Dict[str, str]:
    """Map non-virtual physical interface names to their default IPv4 gateway."""
    routes: Dict[str, str] = {}
    rpath = _get_host_route_file()
    if not rpath or not os.path.isfile(rpath):
        return routes
    try:
        with open(rpath, "r", encoding="utf-8") as f:
            for line in f:
                fields = line.strip().split()
                if len(fields) >= 3 and fields[1] == "00000000":
                    route_iface = fields[0]
                    if _is_virtual_interface(route_iface):
                        continue
                    gw_ip = ""
                    try:
                        gw_hex = fields[2]
                        if len(gw_hex) == 8:
                            gw_bytes = [int(gw_hex[i:i + 2], 16) for i in (6, 4, 2, 0)]
                            cand_gw = ".".join(map(str, gw_bytes))
                            if cand_gw != "0.0.0.0" and not cand_gw.startswith("172."):
                                gw_ip = cand_gw
                    except Exception:
                        pass
                    if route_iface not in routes or gw_ip:
                        routes[route_iface] = gw_ip
    except Exception:
        pass
    return routes


def _has_working_ethernet() -> bool:
    """Return True if a physical wired Ethernet interface has carrier=1 and a valid IPv4 or default route."""
    nd = _get_host_sys_net_dir()
    if not nd or not os.path.isdir(nd):
        return False
    default_routes = _get_default_route_ifaces()
    for ifname in sorted(os.listdir(nd)):
        if _is_virtual_interface(ifname, nd) or ifname.startswith(("wl", "wlan")):
            continue
        if os.path.isdir(os.path.join(nd, ifname, "wireless")) or os.path.isdir(os.path.join(nd, ifname, "phy80211")):
            continue
        cpath = os.path.join(nd, ifname, "carrier")
        has_carrier = False
        try:
            if os.path.isfile(cpath):
                with open(cpath, "r", encoding="utf-8") as cf:
                    has_carrier = (cf.read().strip() == "1")
        except Exception:
            pass
        if not has_carrier:
            continue
        if ifname in default_routes or bool(_get_iface_ipv4_addrs(ifname)):
            return True
    return False


def _has_working_wifi(is_ap_active: Optional[bool] = None) -> bool:
    """Return True if the physical wireless interface is in station mode with link and IPv4/default route."""
    wifi_iface = HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"
    if is_ap_active is None:
        is_ap_active = bool(HOTSPOT_ACTIVE or _is_hotspot_broadcasting(wifi_iface))
    if is_ap_active:
        return False
    nd = _get_host_sys_net_dir()
    if not nd or not os.path.isdir(nd):
        return False
    if_path = os.path.join(nd, wifi_iface)
    if not os.path.isdir(if_path):
        return False
    has_carrier = False
    state_up = False
    try:
        cpath = os.path.join(if_path, "carrier")
        if os.path.isfile(cpath):
            with open(cpath, "r", encoding="utf-8") as cf:
                has_carrier = (cf.read().strip() == "1")
    except Exception:
        pass
    try:
        opath = os.path.join(if_path, "operstate")
        if os.path.isfile(opath):
            with open(opath, "r", encoding="utf-8") as of:
                state_up = (of.read().strip().lower() == "up")
    except Exception:
        pass
    if not (has_carrier or state_up):
        return False
    default_routes = _get_default_route_ifaces()
    if wifi_iface in default_routes or bool(_get_iface_ipv4_addrs(wifi_iface)):
        return True
    return False


def _is_network_connected(is_ap_active: Optional[bool] = None) -> bool:
    """Check if device is connected to working Ethernet or Wi-Fi on the physical host OS."""
    if time.time() < _HOTSPOT_TRANSITION_UNTIL:
        return False
    return bool(_has_working_ethernet() or _has_working_wifi(is_ap_active=is_ap_active))


def _has_hostapd_binary() -> bool:
    rc, _, _ = _run_host_cmd("which hostapd", timeout=3)
    return rc == 0


def _has_dnsmasq_binary() -> bool:
    rc, _, _ = _run_host_cmd("which dnsmasq", timeout=3)
    return rc == 0


def _log_hotspot(msg: str):
    """Log hotspot lifecycle events to stdout (visible in `docker logs core_os_backend`) and /tmp/perfient_hotspot.log."""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [HOTSPOT] {msg}"
    print(line, flush=True)
    logger.info(msg)
    for lpath in ["/host-proc/1/root/tmp/perfient_hotspot.log", f"{HOST_ROOT}/tmp/perfient_hotspot.log", "/tmp/perfient_hotspot.log"]:
        try:
            if os.path.isdir(os.path.dirname(lpath)):
                with open(lpath, "a", encoding="utf-8") as lf:
                    lf.write(line + "\n")
                break
        except Exception:
            pass


def _kill_wireless_daemons(iface: Optional[str] = None, kill_wpa: bool = True, kill_hostapd: bool = True, kill_dnsmasq: bool = True):
    """Safely terminate wireless/hotspot daemons across both container and host PID namespaces
    and remove stale wpa_supplicant control sockets without ever self-killing the caller shell.
    """
    if kill_wpa and iface:
        _run_host_cmd(
            f"wpa_cli -i {shlex.quote(iface)} disconnect 2>/dev/null || true; "
            f"wpa_cli -i {shlex.quote(iface)} terminate 2>/dev/null || true",
            timeout=3,
        )

    # 1. Kill matching daemons inside container's own PID namespace directly via /proc (+ optional pkill)
    if os.name != "nt" and os.path.isdir("/proc"):
        my_pid = os.getpid()
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            pid = int(entry)
            if pid == my_pid:
                continue
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as cf:
                    raw = cf.read()
                if not raw:
                    continue
                parts = [p.decode("utf-8", errors="ignore") for p in raw.split(b"\x00") if p]
                if not parts:
                    continue
                exe_name = os.path.basename(parts[0])
                if "python" in exe_name or "pytest" in exe_name:
                    continue
                cmd_text = " ".join(parts)
                should_kill = (
                    (kill_dnsmasq and exe_name == "dnsmasq" and "192.168.8" in cmd_text)
                    or (kill_hostapd and (exe_name == "hostapd" or "perfient_hostapd" in cmd_text))
                    or (kill_wpa and (exe_name == "wpa_supplicant" or "perfient_wpa_" in cmd_text))
                )
                if should_kill:
                    os.kill(pid, signal.SIGKILL)
            except Exception:
                pass

    if shutil.which("pkill"):
        container_cmds = []
        if kill_dnsmasq:
            container_cmds.append(["pkill", "-9", "-f", "[d]nsmasq.*192\\.168\\.8"])
        if kill_hostapd:
            container_cmds.append(["pkill", "-9", "-x", "hostapd"])
            container_cmds.append(["pkill", "-9", "-f", "[p]erfient_hostapd"])
        if kill_wpa:
            container_cmds.append(["pkill", "-9", "-x", "wpa_supplicant"])
            container_cmds.append(["pkill", "-9", "-f", "[p]erfient_wpa_"])

        for c_cmd in container_cmds:
            try:
                subprocess.run(c_cmd, capture_output=True, text=True, timeout=2)
            except Exception:
                pass

    # 2. Kill matching daemons inside host PID namespace synchronously via systemd-run --wait (and fallback pkill)
    host_parts = []
    if kill_dnsmasq:
        host_parts.append("pkill -9 -f '[d]nsmasq.*192\\.168\\.8' 2>/dev/null || true")
    if kill_hostapd:
        host_parts.append("pkill -9 -x hostapd 2>/dev/null || true")
    if kill_wpa:
        host_parts.append("pkill -9 -x wpa_supplicant 2>/dev/null || true")

    if host_parts:
        joined = "; ".join(host_parts)
        _run_host_cmd(f"systemd-run --quiet --wait --collect sh -c \"{joined}\" 2>/dev/null || ({joined}) || true", timeout=5)

    # 3. Unlink wpa_supplicant control socket directly from Python & host mount namespace
    if kill_wpa and iface:
        for spath in [
            f"/host-proc/1/root/run/wpa_supplicant/{iface}",
            f"/host-proc/1/root/var/run/wpa_supplicant/{iface}",
            f"{HOST_ROOT}/run/wpa_supplicant/{iface}",
            f"{HOST_ROOT}/var/run/wpa_supplicant/{iface}",
        ]:
            try:
                if os.path.lexists(spath):
                    os.remove(spath)
            except Exception:
                pass
        _run_host_cmd(f"rm -rf /var/run/wpa_supplicant/{shlex.quote(iface)} /run/wpa_supplicant/{shlex.quote(iface)} 2>/dev/null || true", timeout=3)

    time.sleep(0.25)


def _start_dhcp_server(iface: str):
    """Start lightweight DHCP & DNS captive portal server for setup hotspot clients (192.168.8.x).
    Listens only on 192.168.8.1 (bind-interfaces) to prevent conflicting with host DNS or systemd-resolved.
    Resolves all domains to 192.168.8.1 to trigger automatic Captive Portal onboarding on mobile devices.
    """
    _kill_wireless_daemons(iface=None, kill_wpa=False, kill_hostapd=False, kill_dnsmasq=True)
    _run_netns_cmd(["ip", "addr", "replace", "192.168.8.1/24", "dev", iface], timeout=3)
    _run_netns_cmd(["ip", "link", "set", "dev", iface, "up"], timeout=3)

    base_args = [
        "dnsmasq",
        "--user=root",
        "--conf-file=/dev/null",
        f"--interface={iface}",
        "--bind-interfaces",
        "--listen-address=192.168.8.1",
        "--except-interface=lo",
        "--no-resolv",
        "--no-poll",
        "--dhcp-range=192.168.8.100,192.168.8.200,255.255.255.0,1h",
        "--dhcp-option=3,192.168.8.1",
        "--dhcp-leasefile=/tmp/perfient_dnsmasq.leases",
    ]
    captive_args = base_args + ["--dhcp-option=6,192.168.8.1", "--address=/#/192.168.8.1"]
    dhcp_only_args = base_args + ["--port=0"]

    if _has_dnsmasq_binary():
        rc, _, err = _run_host_cmd(" ".join(shlex.quote(a) for a in captive_args) + " </dev/null", timeout=5)
        if rc != 0:
            _log_hotspot(f"Host dnsmasq captive mode failed on {iface} (rc={rc}: {err.strip()}); retrying DHCP-only (--port=0)...")
            rc, _, err = _run_host_cmd(" ".join(shlex.quote(a) for a in dhcp_only_args) + " </dev/null", timeout=5)
        _log_hotspot(f"Started host dnsmasq on {iface} (192.168.8.1/24): rc={rc} {err.strip()}")
    elif shutil.which("dnsmasq") and os.path.exists("/host-proc/1/ns/net"):
        rc, _, err = _run_netns_cmd(captive_args, timeout=5)
        if rc != 0:
            _log_hotspot(f"Container netns dnsmasq captive mode failed on {iface} (rc={rc}: {err.strip()}); retrying DHCP-only (--port=0)...")
            rc, _, err = _run_netns_cmd(dhcp_only_args, timeout=5)
        _log_hotspot(f"Started container netns dnsmasq on {iface} (192.168.8.1/24): rc={rc} {err.strip()}")


_HOTSPOT_TOOLS_INSTALLED = False


def _ensure_hotspot_tools():
    """Ensure hostapd and dnsmasq are installed on host if online."""
    global _HOTSPOT_TOOLS_INSTALLED
    if _HOTSPOT_TOOLS_INSTALLED:
        return

    has_hostapd = _has_hostapd_binary()
    has_dnsmasq = _has_dnsmasq_binary()

    if not (has_hostapd and has_dnsmasq):
        if not _is_network_connected():
            _log_hotspot("Offline: skipping host apt-get install for hotspot tools.")
            return
        logger.info("Host missing hostapd or dnsmasq. Attempting apt-get install on host system...")
        install_cmd = (
            "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH; "
            "DEBIAN_FRONTEND=noninteractive apt-get update -y && "
            "DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "
            "hostapd dnsmasq-base wireless-tools iw iproute2"
        )
        rc, out, err = _run_host_cmd(install_cmd, timeout=30)
        logger.info(f"Host apt-get install completed with rc={rc}.")

    _HOTSPOT_TOOLS_INSTALLED = True


def _start_hotspot_ap(force: bool = False, manual: bool = False) -> Tuple[bool, str]:
    """Broadcast temporary setup hotspot Perfient_Setup_<box_name> using host Wi-Fi adapter.
    Tries multiple fallback mechanisms in order:
    1. Host native hostapd daemon + dnsmasq on host
    2. Linux hostapd daemon via containerized perfient_setup_hostapd (with host networking & privileged)
    3. Linux wpa_supplicant in AP mode (mode=2) + dnsmasq
    4. NetworkManager native hotspot (if nmcli is installed on host)

    Verifies actual AP broadcasting via wpa_cli / kernel `iw dev` / `iwconfig` before returning success.
    Returns (True, "") on success, or (False, diagnostic_error_string) on failure.
    """
    global HOTSPOT_ACTIVE, HOTSPOT_MANUAL, HOTSPOT_SSID, HOTSPOT_IFACE, _LAST_HOTSPOT_ERROR
    with HOTSPOT_LOCK:
        iface = _find_wifi_interface() or "wlan0"
        ssid = _get_hotspot_ssid()
        if manual:
            HOTSPOT_MANUAL = True

        # If not forcing restart and hotspot is already active AND genuinely broadcasting, return True
        if not force and HOTSPOT_ACTIVE and _is_hotspot_broadcasting(iface):
            HOTSPOT_SSID = ssid
            HOTSPOT_IFACE = iface
            _LAST_HOTSPOT_ERROR = ""
            return True, ""

        _log_hotspot(f"Triggering setup wireless hotspot: SSID={ssid} on iface={iface} (force={force}, manual={manual})")

        # Clear active state until confirmed
        HOTSPOT_ACTIVE = False
        HOTSPOT_SSID = None
        HOTSPOT_IFACE = iface

        # Ensure tools are installed
        _ensure_hotspot_tools()

        errors = []
        hostapd_conf = (
            f"interface={iface}\n"
            f"driver=nl80211\n"
            f"ssid={ssid}\n"
            f"hw_mode=g\n"
            f"channel=6\n"
            f"wmm_enabled=1\n"
            f"auth_algs=1\n"
            f"ignore_broadcast_ssid=0\n"
        )
        hostapd_minimal_conf = (
            f"interface={iface}\n"
            f"driver=nl80211\n"
            f"ssid={ssid}\n"
            f"hw_mode=g\n"
            f"channel=1\n"
            f"auth_algs=1\n"
            f"ignore_broadcast_ssid=0\n"
        )
        wpa_ap_conf = (
            f"ctrl_interface=/var/run/wpa_supplicant\n"
            f"ap_scan=2\n\n"
            f"network={{\n"
            f'    ssid="{ssid}"\n'
            f"    mode=2\n"
            f"    frequency=2437\n"
            f"    key_mgmt=NONE\n"
            f"}}\n"
        )

        # Step 0: Pre-populate Wi-Fi scan cache before locking radio into AP mode
        if not _CACHED_WIFI_SCAN_RESULTS:
            try:
                _scan_wifi_networks_internal()
            except Exception:
                pass

        # Step 0b: Pre-flight cleanup & mark interface unmanaged in systemd-networkd while in AP mode
        hotspot_net_unit = f"[Match]\nName={iface}\n\n[Link]\nUnmanaged=yes\n"
        for ndir in ["/host-proc/1/root/etc/systemd/network", f"{HOST_ROOT}/etc/systemd/network", "/etc/systemd/network"]:
            if os.path.isdir(ndir):
                try:
                    with open(os.path.join(ndir, "10-perfient-hotspot.network"), "w", encoding="utf-8") as nf:
                        nf.write(hotspot_net_unit)
                except Exception:
                    pass
        _run_host_cmd("networkctl reload 2>/dev/null || true", timeout=3)
        _run_host_cmd("rfkill unblock wifi 2>/dev/null; rfkill unblock all 2>/dev/null || true", timeout=4)
        # Cleanly disassociate station mode and mask/stop any systemd wpa_supplicant/netplan-wpa units
        # so systemd Restart=on-failure cannot respawn station wpa_supplicant and hijack the interface back to client mode.
        _run_host_cmd(
            f"systemctl mask --runtime netplan-wpa-{shlex.quote(iface)}.service wpa_supplicant@{shlex.quote(iface)}.service wpa_supplicant.service 2>/dev/null || true; "
            f"systemctl stop netplan-wpa-{shlex.quote(iface)}.service wpa_supplicant@{shlex.quote(iface)}.service wpa_supplicant.service 2>/dev/null || true; "
            f"systemctl reset-failed netplan-wpa-{shlex.quote(iface)}.service wpa_supplicant@{shlex.quote(iface)}.service wpa_supplicant.service 2>/dev/null || true",
            timeout=5,
        )
        _kill_wireless_daemons(iface=iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)

        if os.path.exists("/var/run/docker.sock"):
            try:
                import docker
                client = docker.from_env(timeout=4)
                try:
                    old_c = client.containers.get("perfient_setup_hostapd")
                    old_c.stop(timeout=2)
                    old_c.remove(force=True)
                except Exception:
                    pass
                finally:
                    client.close()
            except Exception:
                pass

        # Ensure host firewall permits all DHCP/DNS/HTTP traffic on the hotspot interface at position 1
        _run_host_cmd(
            f"nft delete table inet fw4 2>/dev/null || true; "
            f"iptables -C INPUT -i {shlex.quote(iface)} -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i {shlex.quote(iface)} -j ACCEPT 2>/dev/null || true",
            timeout=3,
        )

        # Attempt 1: Linux host native hostapd daemon
        if _has_hostapd_binary():
            _log_hotspot("Attempting setup hotspot via host native hostapd...")
            try:
                _run_host_cmd(
                    f"ip link set dev {shlex.quote(iface)} down 2>/dev/null || true; "
                    f"ip addr flush dev {shlex.quote(iface)} 2>/dev/null || true; "
                    f"iw dev {shlex.quote(iface)} set type __ap 2>/dev/null || true",
                    timeout=5,
                )

                for cpath in ["/host-proc/1/root/tmp/perfient_hostapd.conf", f"{HOST_ROOT}/tmp/perfient_hostapd.conf", "/tmp/perfient_hostapd.conf"]:
                    try:
                        with open(cpath, "w", encoding="utf-8") as f:
                            f.write(hostapd_conf)
                    except Exception:
                        pass

                _run_host_cmd("hostapd -B -f /tmp/perfient_hostapd.log /tmp/perfient_hostapd.conf >/dev/null 2>&1 </dev/null", timeout=6)
                time.sleep(2.0)

                _run_host_cmd(
                    f"ip addr replace 192.168.8.1/24 dev {shlex.quote(iface)} 2>/dev/null || ip addr add 192.168.8.1/24 dev {shlex.quote(iface)} 2>/dev/null || true; "
                    f"ip link set dev {shlex.quote(iface)} up 2>/dev/null || true",
                    timeout=4,
                )
                _start_dhcp_server(iface)

                if _is_hotspot_broadcasting(iface):
                    _log_hotspot(f"Setup hotspot started successfully via host hostapd: SSID={ssid} on {iface}")
                    HOTSPOT_ACTIVE = True
                    HOTSPOT_SSID = ssid
                    _LAST_HOTSPOT_ERROR = ""
                    return True, ""
                else:
                    _, h_log, _ = _run_host_cmd("cat /tmp/perfient_hostapd.log 2>/dev/null || true", timeout=3)
                    log_detail = h_log.strip() or "hostapd failed to broadcast AP beacons"
                    errors.append(f"host hostapd: {log_detail}")
                    _log_hotspot(f"host hostapd attempt failed: {log_detail}")
            except Exception as exc:
                errors.append(f"host hostapd: {exc}")
        else:
            errors.append("host hostapd: hostapd binary not found on host OS")

        # Attempt 2 (PROMOTED): Containerized hostapd + dnsmasq (perfient_setup_hostapd)
        target_img = _get_core_docker_image()
        if target_img and os.path.exists("/var/run/docker.sock"):
            try:
                import docker
                client = docker.from_env(timeout=6)
                try:
                    _log_hotspot(f"Attempting containerized setup hotspot using image {target_img} on {iface}...")
                    _kill_wireless_daemons(iface=iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
                    q_iface = shlex.quote(iface)
                    wpa_ap_container_conf = (
                        f"ctrl_interface=/tmp/wpa_supplicant\n"
                        f"ap_scan=2\n\n"
                        f"network={{\n"
                        f'    ssid="{ssid}"\n'
                        f"    mode=2\n"
                        f"    frequency=2437\n"
                        f"    key_mgmt=NONE\n"
                        f"}}\n"
                    )
                    script_content = f"""#!/bin/sh
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH
IFACE={q_iface}

HELPER_PID=""
cleanup_helper() {{
    if [ -n "$HELPER_PID" ]; then
        kill -9 "$HELPER_PID" 2>/dev/null || true
    fi
    if [ -f /tmp/perfient_dnsmasq.pid ]; then
        DPID=$(cat /tmp/perfient_dnsmasq.pid 2>/dev/null || true)
        [ -n "$DPID" ] && kill -9 "$DPID" 2>/dev/null || true
    fi
}}
trap cleanup_helper EXIT TERM INT

rfkill unblock wifi 2>/dev/null || true
rfkill unblock all 2>/dev/null || true
pkill -9 -f "[w]pa_supplicant.*$IFACE" 2>/dev/null || true
pkill -9 -x hostapd 2>/dev/null || true
pkill -9 -f "[d]nsmasq.*192.168.8" 2>/dev/null || true

ip link set dev "$IFACE" down 2>/dev/null || true
ip addr flush dev "$IFACE" 2>/dev/null || true
iw dev "$IFACE" set type __ap 2>/dev/null || true

cat <<'PERFIENT_EOF' > /tmp/perfient_hostapd.conf
{hostapd_conf.rstrip()}
PERFIENT_EOF

cat <<'PERFIENT_EOF' > /tmp/perfient_hostapd_minimal.conf
{hostapd_minimal_conf.rstrip()}
PERFIENT_EOF

cat <<'PERFIENT_EOF' > /tmp/perfient_wpa_ap.conf
{wpa_ap_container_conf.rstrip()}
PERFIENT_EOF

start_dhcp_helper() {{
    sleep 2
    ip addr replace 192.168.8.1/24 dev "$IFACE" 2>/dev/null || ip addr add 192.168.8.1/24 dev "$IFACE" 2>/dev/null || true
    ip link set dev "$IFACE" up 2>/dev/null || true
    dnsmasq --user=root --pid-file=/tmp/perfient_dnsmasq.pid --conf-file=/dev/null --interface="$IFACE" --bind-interfaces --listen-address=192.168.8.1 --except-interface=lo --no-resolv --no-poll --dhcp-range=192.168.8.100,192.168.8.200,255.255.255.0,1h --dhcp-option=3,192.168.8.1 --dhcp-option=6,192.168.8.1 --dhcp-leasefile=/tmp/perfient_dnsmasq.leases --address=/#/192.168.8.1 || \
    dnsmasq --user=root --pid-file=/tmp/perfient_dnsmasq.pid --port=0 --conf-file=/dev/null --interface="$IFACE" --bind-interfaces --listen-address=192.168.8.1 --except-interface=lo --no-resolv --no-poll --dhcp-range=192.168.8.100,192.168.8.200,255.255.255.0,1h --dhcp-option=3,192.168.8.1 --dhcp-leasefile=/tmp/perfient_dnsmasq.leases || true
    while true; do
        sleep 4
        ip addr show dev "$IFACE" 2>/dev/null | grep -q '192.168.8.1' || (ip addr replace 192.168.8.1/24 dev "$IFACE" 2>/dev/null; ip link set dev "$IFACE" up 2>/dev/null || true)
    done
}}

start_dhcp_helper &
HELPER_PID=$!

if command -v hostapd >/dev/null 2>&1; then
    hostapd /tmp/perfient_hostapd.conf && exit 0
    ip link set dev "$IFACE" down 2>/dev/null || true
    iw dev "$IFACE" set type __ap 2>/dev/null || true
    hostapd /tmp/perfient_hostapd_minimal.conf && exit 0
fi

if command -v wpa_supplicant >/dev/null 2>&1; then
    ip link set dev "$IFACE" down 2>/dev/null || true
    iw dev "$IFACE" set type managed 2>/dev/null || true
    ip link set dev "$IFACE" up 2>/dev/null || true
    mkdir -p /tmp/wpa_supplicant
    exec wpa_supplicant -D nl80211,wext -i "$IFACE" -c /tmp/perfient_wpa_ap.conf
else
    echo "Neither hostapd nor wpa_supplicant found" >&2
    exit 1
fi
"""
                    c = client.containers.run(
                        target_img,
                        command=["sh", "-c", script_content],
                        name="perfient_setup_hostapd",
                        network_mode="host",
                        pid_mode="host",
                        privileged=True,
                        detach=True,
                    )
                    ap_started = False
                    logs = ""
                    for _ in range(16):
                        time.sleep(0.5)
                        c.reload()
                        logs = c.logs().decode("utf-8", errors="ignore").strip()
                        if c.status != "running":
                            break
                        rc_iw, out_iw, _ = _run_netns_cmd(["iw", "dev", iface, "info"], timeout=2)
                        if (
                            "AP-ENABLED" in logs
                            or "mode=AP" in logs
                            or (rc_iw == 0 and "type AP" in out_iw)
                            or _is_hotspot_broadcasting(iface)
                        ):
                            ap_started = True
                            break

                    if ap_started:
                        _log_hotspot(f"Setup hotspot started successfully via containerized AP: SSID={ssid} on {iface}")
                        HOTSPOT_ACTIVE = True
                        HOTSPOT_SSID = ssid
                        _LAST_HOTSPOT_ERROR = ""
                        return True, ""
                    else:
                        errors.append(f"container hostapd ({c.status}): {logs or 'exited immediately'}")
                        _log_hotspot(f"container hostapd failed ({c.status}): {logs}")
                        try:
                            c.stop(timeout=2)
                            c.remove(force=True)
                        except Exception:
                            pass
                finally:
                    client.close()
            except Exception as d_exc:
                errors.append(f"container hostapd: {d_exc}")
                _log_hotspot(f"container hostapd exception: {d_exc}")

        # Attempt 3: Linux host native wpa_supplicant in AP mode (mode=2)
        has_wpa_rc, _, _ = _run_host_cmd("which wpa_supplicant", timeout=3)
        if has_wpa_rc == 0 or os.path.exists(f"{HOST_ROOT}/sbin/wpa_supplicant") or os.path.exists(f"{HOST_ROOT}/usr/sbin/wpa_supplicant"):
            _log_hotspot(f"Attempting setup hotspot via host native wpa_supplicant AP mode on {iface}...")
            try:
                # Stop NetworkManager from managing this interface while in AP mode so it doesn't wipe our static IP
                _run_host_cmd(f"nmcli dev set {shlex.quote(iface)} managed no 2>/dev/null || true", timeout=3)
                _run_host_cmd(
                    f"systemctl mask --runtime netplan-wpa-{shlex.quote(iface)}.service wpa_supplicant@{shlex.quote(iface)}.service wpa_supplicant.service 2>/dev/null || true; "
                    f"systemctl stop netplan-wpa-{shlex.quote(iface)}.service wpa_supplicant@{shlex.quote(iface)}.service wpa_supplicant.service 2>/dev/null || true",
                    timeout=4,
                )
                _kill_wireless_daemons(iface=iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
                _run_host_cmd(f"ip link set dev {shlex.quote(iface)} down 2>/dev/null || true; ip addr flush dev {shlex.quote(iface)} 2>/dev/null || true", timeout=4)
                time.sleep(0.5)
                _run_host_cmd(f"ip link set dev {shlex.quote(iface)} up 2>/dev/null || true", timeout=4)

                for cpath in [
                    "/host-proc/1/root/etc/perfient_wpa_ap.conf",
                    f"{HOST_ROOT}/etc/perfient_wpa_ap.conf",
                    "/etc/perfient_wpa_ap.conf",
                    "/host-proc/1/root/tmp/perfient_wpa_ap.conf",
                    f"{HOST_ROOT}/tmp/perfient_wpa_ap.conf",
                    "/tmp/perfient_wpa_ap.conf",
                ]:
                    try:
                        with open(cpath, "w", encoding="utf-8") as f:
                            f.write(wpa_ap_conf)
                    except Exception:
                        pass

                w_rc, w_out, w_err = _run_host_cmd(
                    f"mkdir -p /var/run/wpa_supplicant 2>/dev/null || true; "
                    f"rm -f /tmp/perfient_wpa_ap.log 2>/dev/null || true; "
                    f"wpa_supplicant -B -f /tmp/perfient_wpa_ap.log -D nl80211 -i {shlex.quote(iface)} -c /etc/perfient_wpa_ap.conf >/dev/null 2>&1 </dev/null",
                    timeout=8,
                )
                _log_hotspot(f"Spawned wpa_supplicant AP daemon on {iface}: rc={w_rc} err={w_err.strip()}")

                # Poll up to 5 seconds for wpa_supplicant to enter mode=AP & wpa_state=COMPLETED
                ap_ready = False
                for _ in range(10):
                    time.sleep(0.5)
                    if _is_hotspot_broadcasting(iface):
                        ap_ready = True
                        break

                # Assign static IP 192.168.8.1/24 to AP interface
                _run_host_cmd(f"ip addr replace 192.168.8.1/24 dev {shlex.quote(iface)}; ip link set dev {shlex.quote(iface)} up 2>/dev/null || true", timeout=3)
                # Ensure firewall permits all DNS, DHCP, and HTTP traffic from the setup AP interface.
                _run_host_cmd("nft delete table inet fw4 2>/dev/null || true", timeout=3)
                _run_host_cmd(f"iptables -C INPUT -i {shlex.quote(iface)} -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i {shlex.quote(iface)} -j ACCEPT 2>/dev/null || true", timeout=3)
                _start_dhcp_server(iface)
                time.sleep(0.5)
                # Double-check IP is present
                _run_host_cmd(f"ip addr show dev {shlex.quote(iface)} | grep -q '192.168.8.1' || ip addr replace 192.168.8.1/24 dev {shlex.quote(iface)}", timeout=3)

                if ap_ready or _is_hotspot_broadcasting(iface):
                    _log_hotspot(f"Setup hotspot started successfully via host wpa_supplicant AP mode: SSID={ssid} on {iface}")
                    HOTSPOT_ACTIVE = True
                    HOTSPOT_SSID = ssid
                    _LAST_HOTSPOT_ERROR = ""
                    return True, ""
                else:
                    _, st_out, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(iface)} status 2>/dev/null || cat /tmp/perfient_wpa_ap.log 2>/dev/null || true", timeout=3)
                    err_detail = w_err.strip() or st_out.strip() or "failed to enter AP mode"
                    errors.append(f"host wpa_supplicant: {err_detail}")
                    _log_hotspot(f"host wpa_supplicant AP mode failed: {err_detail}")
            except Exception as exc:
                errors.append(f"host wpa_supplicant: {exc}")
                _log_hotspot(f"host wpa_supplicant AP mode exception: {exc}")
        else:
            errors.append("host wpa_supplicant: not found on host OS")

        # Attempt 4: NetworkManager native hotspot (if nmcli exists on host)
        has_nmcli_rc, _, _ = _run_host_cmd("which nmcli", timeout=3)
        if has_nmcli_rc == 0:
            logger.info("Attempting setup hotspot via host NetworkManager nmcli...")
            _run_host_cmd(f"nmcli radio wifi on 2>/dev/null; nmcli dev set {shlex.quote(iface)} managed yes 2>/dev/null || true", timeout=4)
            commands = [
                ["nmcli", "dev", "wifi", "hotspot", "ifname", iface, "ssid", ssid],
                ["chroot", HOST_ROOT, "nmcli", "dev", "wifi", "hotspot", "ifname", iface, "ssid", ssid],
            ]
            for cmd in commands:
                rc, stdout, stderr = _run_host_cmd(cmd, timeout=12)
                time.sleep(1.5)
                if rc == 0 and _is_hotspot_broadcasting(iface):
                    logger.info(f"Setup hotspot started successfully via nmcli: {stdout.strip()}")
                    HOTSPOT_ACTIVE = True
                    HOTSPOT_SSID = ssid
                    _LAST_HOTSPOT_ERROR = ""
                    return True, ""
                elif stderr.strip():
                    errors.append(f"nmcli: {stderr.strip()}")

        err_summary = "; ".join(errors) if errors else "Could not broadcast AP mode on Wi-Fi interface"
        _log_hotspot(f"All setup hotspot activation attempts failed: {err_summary}")
        _LAST_HOTSPOT_ERROR = err_summary
        HOTSPOT_ACTIVE = False
        HOTSPOT_MANUAL = False
        HOTSPOT_SSID = None
        return False, err_summary


def _snapshot_previous_wifi() -> Optional[Dict[str, Any]]:
    """Capture active station Wi-Fi connection details before starting temporary tethering."""
    wifi_iface = _find_wifi_interface() or "wlan0"
    if HOTSPOT_ACTIVE or _is_hotspot_broadcasting(wifi_iface):
        return None

    prev_ssid: Optional[str] = None
    nmcli_active = False

    # 1. Inspect kernel nl80211 link state via container/host iw
    rc, iw_out, _ = _run_netns_cmd(["iw", "dev", wifi_iface, "link"], timeout=3)
    if rc == 0 and "SSID:" in iw_out:
        for line in iw_out.splitlines():
            if "SSID:" in line:
                candidate = line.split("SSID:", 1)[1].strip()
                if candidate and not candidate.startswith("Perfient_Setup_"):
                    prev_ssid = candidate
                    break

    # 2. Fallback to wpa_cli status
    if not prev_ssid:
        rc, wpa_out, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(wifi_iface)} status 2>/dev/null", timeout=3)
        if rc == 0 and "wpa_state=COMPLETED" in wpa_out and "mode=AP" not in wpa_out:
            for line in wpa_out.splitlines():
                if line.startswith("ssid="):
                    candidate = line.split("=", 1)[1].strip()
                    if candidate and not candidate.startswith("Perfient_Setup_"):
                        prev_ssid = candidate
                        break

    # 3. Fallback to NetworkManager nmcli when installed
    nm_present = os.path.isdir("/run/NetworkManager") or os.path.isdir(f"{HOST_ROOT}/run/NetworkManager")
    if not prev_ssid and nm_present:
        rc, nm_out, _ = _run_host_cmd(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"], timeout=3)
        if rc == 0 and nm_out.strip():
            for line in nm_out.splitlines():
                parts = re.split(r'(?<!\\):', line.strip())
                parts = [p.replace(r'\:', ':').strip() for p in parts]
                if len(parts) >= 4:
                    d_name, d_type, d_state, d_conn = parts[0], parts[1].lower(), parts[2].lower(), parts[3]
                    if d_state == "connected" and (any(k in d_type for k in ["wifi", "wireless", "802-11"]) or d_name == wifi_iface):
                        if d_conn and d_conn != "--" and not d_conn.startswith("Perfient_Setup_"):
                            prev_ssid = d_conn
                            nmcli_active = True
                            break

    # 4. Fallback to active carrier + valid non-hotspot IPv4 + saved SSID config
    if not prev_ssid:
        ipc, ip_out, _ = _run_netns_cmd(["ip", "-4", "addr", "show", "dev", wifi_iface], timeout=2)
        has_valid_ip = False
        if ipc == 0 and ip_out:
            for ip_addr in re.findall(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/", ip_out):
                if not ip_addr.startswith(("127.", "169.254.", "192.168.8.")):
                    has_valid_ip = True
                    break
        if has_valid_ip:
            for wconf in [
                "/host-proc/1/root/etc/perfient_wpa_sta.conf",
                f"{HOST_ROOT}/etc/perfient_wpa_sta.conf",
                "/etc/perfient_wpa_sta.conf",
                f"/host-proc/1/root/run/netplan/wpa-{wifi_iface}.conf",
                f"{HOST_ROOT}/run/netplan/wpa-{wifi_iface}.conf",
                f"/run/netplan/wpa-{wifi_iface}.conf",
            ]:
                try:
                    if os.path.isfile(wconf):
                        with open(wconf, "r", encoding="utf-8", errors="ignore") as wf:
                            for wline in wf:
                                sline = wline.strip()
                                if sline.startswith("ssid="):
                                    candidate = sline.split("=", 1)[1].strip().strip('"\'')
                                    if candidate and not candidate.startswith("Perfient_Setup_"):
                                        prev_ssid = candidate
                                        break
                    if prev_ssid:
                        break
                except Exception:
                    pass
            if not prev_ssid:
                try:
                    candidate = (server._load_box_settings().get("wifi_network") or {}).get("ssid")
                    if candidate and not str(candidate).startswith("Perfient_Setup_"):
                        prev_ssid = str(candidate)
                except Exception:
                    pass

    if not prev_ssid:
        return None

    # Determine backing configuration source
    source = "wpa_sta"
    netplan_wpa_content = None
    for np_wpa in [
        f"/host-proc/1/root/run/netplan/wpa-{wifi_iface}.conf",
        f"{HOST_ROOT}/run/netplan/wpa-{wifi_iface}.conf",
        f"/run/netplan/wpa-{wifi_iface}.conf",
    ]:
        try:
            if os.path.isfile(np_wpa):
                with open(np_wpa, "r", encoding="utf-8", errors="ignore") as rf:
                    netplan_wpa_content = rf.read()
                break
        except Exception:
            pass

    if netplan_wpa_content:
        source = "netplan"
        for copy_path in [
            "/host-proc/1/root/tmp/perfient_prev_wpa_sta.conf",
            f"{HOST_ROOT}/tmp/perfient_prev_wpa_sta.conf",
            "/tmp/perfient_prev_wpa_sta.conf",
        ]:
            try:
                if os.path.isdir(os.path.dirname(copy_path)):
                    with open(copy_path, "w", encoding="utf-8") as cf:
                        cf.write(netplan_wpa_content)
                    try:
                        os.chmod(copy_path, 0o600)
                    except Exception:
                        pass
            except Exception:
                pass
    elif any(
        os.path.isfile(p)
        for p in [
            "/host-proc/1/root/etc/perfient_wpa_sta.conf",
            f"{HOST_ROOT}/etc/perfient_wpa_sta.conf",
            "/etc/perfient_wpa_sta.conf",
        ]
    ):
        source = "perfient_wpa_sta"
    elif nmcli_active or nm_present:
        source = "nmcli"

    _log_hotspot(f"Snapshotted previous Wi-Fi SSID '{prev_ssid}' on {wifi_iface} (source={source})")
    return {"ssid": prev_ssid, "iface": wifi_iface, "source": source}


def _cancel_manual_hotspot_timer():
    """Cancel any scheduled manual hotspot 5-minute fallback timer."""
    global _HOTSPOT_FALLBACK_TIMER, HOTSPOT_MANUAL_EXPIRES_AT
    timer = _HOTSPOT_FALLBACK_TIMER
    _HOTSPOT_FALLBACK_TIMER = None
    HOTSPOT_MANUAL_EXPIRES_AT = 0.0
    if timer is not None:
        try:
            timer.cancel()
        except Exception:
            pass


def _restore_previous_wifi_after_hotspot(
    reason: str = "timeout",
    preserve_error: bool = False,
    previous_wifi: Optional[Dict[str, Any]] = None,
) -> bool:
    """Stop temporary hotspot and restore the Wi-Fi station connection that was active before tethering."""
    global _HOTSPOT_PREVIOUS_WIFI, _LAST_HOTSPOT_ERROR
    saved_err = _LAST_HOTSPOT_ERROR if preserve_error else ""
    _cancel_manual_hotspot_timer()
    prev_wifi = previous_wifi if previous_wifi is not None else _HOTSPOT_PREVIOUS_WIFI
    _HOTSPOT_PREVIOUS_WIFI = None
    prev_ssid = (prev_wifi or {}).get("ssid")
    _log_hotspot(f"Restoring previous Wi-Fi ({prev_ssid or 'saved profile'}) after hotspot ({reason})...")
    _stop_hotspot_ap(restore_sta=True, previous_wifi=prev_wifi)
    if preserve_error:
        _LAST_HOTSPOT_ERROR = saved_err
    return True


def _on_manual_hotspot_timeout():
    """Handle expiration of the 5-minute manual tethering window."""
    if HOTSPOT_MANUAL or _HOTSPOT_PREVIOUS_WIFI:
        if HOTSPOT_MANUAL_EXPIRES_AT > 0 and time.time() >= HOTSPOT_MANUAL_EXPIRES_AT - 1.0:
            _restore_previous_wifi_after_hotspot(reason="5-minute timeout expired")


def _schedule_manual_hotspot_fallback(prev_wifi: Dict[str, Any], timeout_seconds: float = HOTSPOT_MANUAL_TIMEOUT_SECONDS):
    """Limit Wi-Fi-triggered manual tethering to 5 minutes, then fall back to prev_wifi."""
    global _HOTSPOT_PREVIOUS_WIFI, _HOTSPOT_FALLBACK_TIMER, HOTSPOT_MANUAL_EXPIRES_AT
    _cancel_manual_hotspot_timer()
    _HOTSPOT_PREVIOUS_WIFI = dict(prev_wifi)
    HOTSPOT_MANUAL_EXPIRES_AT = time.time() + float(timeout_seconds)
    timer = threading.Timer(float(timeout_seconds), _on_manual_hotspot_timeout)
    timer.daemon = True
    _HOTSPOT_FALLBACK_TIMER = timer
    timer.start()
    _log_hotspot(
        f"Scheduled {int(timeout_seconds)}s tethering limit; will restore Wi-Fi '{prev_wifi.get('ssid')}' on expiry."
    )


def _stop_hotspot_ap(restore_sta: bool = False, previous_wifi: Optional[Dict[str, Any]] = None) -> bool:
    """Tear down temporary setup hotspot and restore client STA mode."""
    global HOTSPOT_ACTIVE, HOTSPOT_MANUAL, HOTSPOT_SSID, HOTSPOT_IFACE, _WIFI_CONNECTING_UNTIL, HOTSPOT_MANUAL_EXPIRES_AT, _HOTSPOT_PREVIOUS_WIFI
    _cancel_manual_hotspot_timer()
    with HOTSPOT_LOCK:
        if previous_wifi is None and restore_sta:
            previous_wifi = _HOTSPOT_PREVIOUS_WIFI
        _HOTSPOT_PREVIOUS_WIFI = None
        ssid = HOTSPOT_SSID or _get_hotspot_ssid()
        iface = (previous_wifi or {}).get("iface") or HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"
        _log_hotspot(f"Stopping setup wireless hotspot: {ssid} on {iface} (restore_sta={restore_sta})")

        # 0. Terminate containerized hostapd if running
        if os.path.exists("/var/run/docker.sock"):
            try:
                import docker
                client = docker.from_env(timeout=4)
                try:
                    c = client.containers.get("perfient_setup_hostapd")
                    c.stop(timeout=2)
                    c.remove(force=True)
                except Exception:
                    pass
                finally:
                    client.close()
            except Exception:
                pass

        # 1. Disconnect hotspot connection in NetworkManager
        for cmd in [
            ["nmcli", "con", "down", "Hotspot"],
            ["nmcli", "con", "down", ssid],
        ]:
            _run_host_cmd(cmd, timeout=4)
        _run_host_cmd(f"nmcli dev set {shlex.quote(iface)} managed yes 2>/dev/null || true", timeout=3)

        # 2. Terminate host hostapd, wpa_supplicant AP instances, and hotspot dnsmasq, and unmask systemd wpa units
        _kill_wireless_daemons(iface=iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
        _run_host_cmd(
            f"systemctl unmask --runtime netplan-wpa-{shlex.quote(iface)}.service wpa_supplicant@{shlex.quote(iface)}.service wpa_supplicant.service 2>/dev/null || true",
            timeout=4,
        )

        # 4. Clean up AP config files and systemd-networkd Unmanaged override so STA mode can use DHCP
        for f in [
            "/host-proc/1/root/etc/perfient_wpa_ap.conf", f"{HOST_ROOT}/etc/perfient_wpa_ap.conf", "/etc/perfient_wpa_ap.conf",
            "/host-proc/1/root/etc/perfient_hostapd.conf", f"{HOST_ROOT}/etc/perfient_hostapd.conf", "/etc/perfient_hostapd.conf",
            "/host-proc/1/root/tmp/perfient_hostapd.conf", f"{HOST_ROOT}/tmp/perfient_hostapd.conf", "/tmp/perfient_hostapd.conf",
            "/host-proc/1/root/tmp/perfient_wpa_ap.conf", f"{HOST_ROOT}/tmp/perfient_wpa_ap.conf", "/tmp/perfient_wpa_ap.conf",
            "/host-proc/1/root/etc/systemd/network/10-perfient-hotspot.network", f"{HOST_ROOT}/etc/systemd/network/10-perfient-hotspot.network", "/etc/systemd/network/10-perfient-hotspot.network",
        ]:
            try:
                if os.path.isfile(f):
                    os.remove(f)
            except Exception:
                pass

        # 5. Flush IP address, reset wireless interface to station (managed) mode, reload systemd-networkd, and bring interface up
        _run_host_cmd(
            f"ip link set dev {shlex.quote(iface)} down 2>/dev/null || true; "
            f"ip addr flush dev {shlex.quote(iface)} 2>/dev/null || true; "
            f"iw dev {shlex.quote(iface)} set type managed 2>/dev/null || true; "
            f"ip link set dev {shlex.quote(iface)} up 2>/dev/null || true; "
            f"rfkill unblock wifi 2>/dev/null || true; "
            f"networkctl reload 2>/dev/null || true",
            timeout=4,
        )

        # 5b. If requested (e.g. manual Stop Hotspot, 5-min expiry, or failed tethering) restore STA connection
        if restore_sta:
            _WIFI_CONNECTING_UNTIL = time.time() + 25.0
            prev_source = (previous_wifi or {}).get("source")
            prev_ssid = (previous_wifi or {}).get("ssid")
            has_perfient_sta = any(
                os.path.isfile(p)
                for p in [
                    "/host-proc/1/root/etc/perfient_wpa_sta.conf",
                    f"{HOST_ROOT}/etc/perfient_wpa_sta.conf",
                    "/etc/perfient_wpa_sta.conf",
                ]
            )
            has_prev_sta = any(
                os.path.isfile(p)
                for p in [
                    "/host-proc/1/root/tmp/perfient_prev_wpa_sta.conf",
                    f"{HOST_ROOT}/tmp/perfient_prev_wpa_sta.conf",
                    "/tmp/perfient_prev_wpa_sta.conf",
                ]
            )
            sta_started = False

            if prev_source == "nmcli" and prev_ssid:
                nm_rc, _, _ = _run_host_cmd(
                    f"nmcli dev set {shlex.quote(iface)} managed yes 2>/dev/null || true; "
                    f"nmcli con up {shlex.quote(prev_ssid)} 2>/dev/null",
                    timeout=12,
                )
                sta_started = (nm_rc == 0)

            if not sta_started and prev_source == "netplan":
                _run_host_cmd(
                    f"systemctl unmask --runtime netplan-wpa-{shlex.quote(iface)}.service 2>/dev/null || true; "
                    f"systemctl start netplan-wpa-{shlex.quote(iface)}.service 2>/dev/null || netplan apply 2>/dev/null || true",
                    timeout=10,
                )
                wrc, wout, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(iface)} status 2>/dev/null", timeout=3)
                if wrc == 0 and any(st in wout for st in ("wpa_state=COMPLETED", "wpa_state=ASSOCIATING", "wpa_state=4WAY_HANDSHAKE")):
                    sta_started = True
                elif has_prev_sta:
                    _run_host_cmd(
                        f"mkdir -p /var/run/wpa_supplicant 2>/dev/null || true; "
                        f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(iface)} -c /tmp/perfient_prev_wpa_sta.conf >/dev/null 2>&1 </dev/null || true",
                        timeout=6,
                    )
                    sta_started = True

            if not sta_started and has_perfient_sta:
                _run_host_cmd(
                    f"mkdir -p /var/run/wpa_supplicant 2>/dev/null || true; "
                    f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(iface)} -c /etc/perfient_wpa_sta.conf >/dev/null 2>&1 </dev/null || true",
                    timeout=6,
                )
                sta_started = True
            elif not sta_started and has_prev_sta:
                _run_host_cmd(
                    f"mkdir -p /var/run/wpa_supplicant 2>/dev/null || true; "
                    f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(iface)} -c /tmp/perfient_prev_wpa_sta.conf >/dev/null 2>&1 </dev/null || true",
                    timeout=6,
                )
                sta_started = True

            _run_host_cmd(
                f"networkctl reload 2>/dev/null || true; "
                f"networkctl reconfigure {shlex.quote(iface)} 2>/dev/null || systemctl restart systemd-networkd 2>/dev/null || true; "
                f"dhclient -1 {shlex.quote(iface)} 2>/dev/null || true",
                timeout=8,
            )

        # 6. Ensure OpenWrt is stopped if not in custom gateway/repeater mode
        try:
            try:
                from routers.network import get_openwrt_config_dir, _restart_or_stop_openwrt_container, _load_routing_settings
                routing_cfg = _load_routing_settings()
            except (ImportError, AttributeError):
                from routers.network import get_openwrt_config_dir, _restart_or_stop_openwrt_container
                from core.config import DEFAULT_NETWORK_ROUTING
                routing_cfg = server._load_box_settings().get("network_routing") or dict(DEFAULT_NETWORK_ROUTING)

            if routing_cfg.get("mode") not in ("gateway", "repeater"):
                cfg_dir = get_openwrt_config_dir(create=False)
                if cfg_dir is not None:
                    (cfg_dir / "wireless").write_text("# OpenWrt Wireless Configuration - Disabled\nconfig wifi-device 'radio0'\n\toption type 'mac80211'\n\toption disabled '1'\n", encoding="utf-8")
                    (cfg_dir / "network").write_text("# OpenWrt Network Configuration - Disabled\nconfig interface 'loopback'\n\toption device 'lo'\n\toption proto 'static'\n\toption ipaddr '127.0.0.1'\n\toption netmask '255.0.0.0'\n", encoding="utf-8")
                    (cfg_dir / "dhcp").write_text("# OpenWrt DHCP Configuration - Disabled\n", encoding="utf-8")
                _restart_or_stop_openwrt_container("stop")
        except Exception:
            pass

        HOTSPOT_ACTIVE = False
        HOTSPOT_MANUAL = False
        HOTSPOT_SSID = None
        HOTSPOT_MANUAL_EXPIRES_AT = 0.0

        # 7. Re-announce mDNS identity on active interfaces
        _announce_mdns_identity()
        return True


def _get_saved_wifi_ssids(iface: Optional[str] = None) -> List[str]:
    """Return deduplicated list of saved/known station SSIDs ordered by priority."""
    wifi_iface = iface or HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"
    candidates: List[str] = []

    if _HOTSPOT_PREVIOUS_WIFI and _HOTSPOT_PREVIOUS_WIFI.get("ssid"):
        candidates.append(str(_HOTSPOT_PREVIOUS_WIFI["ssid"]))

    wpa_conf_paths = [
        "/host-proc/1/root/etc/perfient_wpa_sta.conf",
        f"{HOST_ROOT}/etc/perfient_wpa_sta.conf",
        "/etc/perfient_wpa_sta.conf",
        "/host-proc/1/root/tmp/perfient_prev_wpa_sta.conf",
        f"{HOST_ROOT}/tmp/perfient_prev_wpa_sta.conf",
        "/tmp/perfient_prev_wpa_sta.conf",
        f"/host-proc/1/root/run/netplan/wpa-{wifi_iface}.conf",
        f"{HOST_ROOT}/run/netplan/wpa-{wifi_iface}.conf",
        f"/run/netplan/wpa-{wifi_iface}.conf",
    ]
    for wpath in wpa_conf_paths:
        try:
            if os.path.isfile(wpath):
                with open(wpath, "r", encoding="utf-8", errors="ignore") as wf:
                    for line in wf:
                        sline = line.strip()
                        if sline.startswith("ssid="):
                            val = sline.split("=", 1)[1].strip().strip('"\'')
                            if val:
                                candidates.append(val)
        except Exception:
            pass

    try:
        candidates.extend(_get_host_netplan_wifis())
    except Exception:
        pass

    try:
        for prof in _get_host_wifi_profiles():
            if prof.get("ssid"):
                candidates.append(str(prof["ssid"]))
    except Exception:
        pass

    try:
        box_ssid = (server._load_box_settings().get("wifi_network") or {}).get("ssid")
        if box_ssid:
            candidates.append(str(box_ssid))
    except Exception:
        pass

    seen = set()
    result: List[str] = []
    for s in candidates:
        s_clean = s.strip()
        if not s_clean or s_clean.startswith("Perfient_Setup_") or s_clean in seen:
            continue
        seen.add(s_clean)
        result.append(s_clean)
    return result


def _has_saved_wifi_config(iface: Optional[str] = None) -> bool:
    """Return True if any saved station Wi-Fi SSID or host config file exists."""
    wifi_iface = iface or HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"
    if _get_saved_wifi_ssids(wifi_iface):
        return True
    conf_paths = [
        "/host-proc/1/root/etc/perfient_wpa_sta.conf",
        f"{HOST_ROOT}/etc/perfient_wpa_sta.conf",
        "/etc/perfient_wpa_sta.conf",
        "/host-proc/1/root/tmp/perfient_prev_wpa_sta.conf",
        f"{HOST_ROOT}/tmp/perfient_prev_wpa_sta.conf",
        "/tmp/perfient_prev_wpa_sta.conf",
        f"/host-proc/1/root/run/netplan/wpa-{wifi_iface}.conf",
        f"{HOST_ROOT}/run/netplan/wpa-{wifi_iface}.conf",
        f"/run/netplan/wpa-{wifi_iface}.conf",
    ]
    return any(os.path.isfile(p) for p in conf_paths)


def _has_hotspot_clients(iface: Optional[str] = None) -> bool:
    """Return True if captive portal was used recently or any Wi-Fi client is associated to AP."""
    if _LAST_CAPTIVE_ACTIVITY_AT > 0 and (time.time() - _LAST_CAPTIVE_ACTIVITY_AT) < 60.0:
        return True
    target_iface = iface or HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"
    try:
        rc, out, _ = _run_netns_cmd(["iw", "dev", target_iface, "station", "dump"], timeout=2)
        if rc == 0 and out and "Station " in out:
            return True
    except Exception:
        pass
    return False


def _try_reconnect_saved_wifi(
    iface: Optional[str] = None,
    wait_seconds: float = 12.0,
    scan_first: bool = False,
) -> bool:
    """Attempt to reconnect saved station Wi-Fi; returns True only once working Ethernet/Wi-Fi is up."""
    wifi_iface = iface or HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"
    if not _has_saved_wifi_config(wifi_iface):
        return False

    saved_ssids = _get_saved_wifi_ssids(wifi_iface)

    for f in [
        "/host-proc/1/root/etc/systemd/network/10-perfient-hotspot.network",
        f"{HOST_ROOT}/etc/systemd/network/10-perfient-hotspot.network",
        "/etc/systemd/network/10-perfient-hotspot.network",
    ]:
        try:
            if os.path.isfile(f):
                os.remove(f)
        except Exception:
            pass

    _run_host_cmd(
        f"systemctl unmask --runtime netplan-wpa-{shlex.quote(wifi_iface)}.service wpa_supplicant@{shlex.quote(wifi_iface)}.service wpa_supplicant.service 2>/dev/null || true; "
        f"rfkill unblock wifi 2>/dev/null; rfkill unblock all 2>/dev/null || true; "
        f"ip link set dev {shlex.quote(wifi_iface)} down 2>/dev/null || true; "
        f"iw dev {shlex.quote(wifi_iface)} set type managed 2>/dev/null || true; "
        f"ip link set dev {shlex.quote(wifi_iface)} up 2>/dev/null || true",
        timeout=5,
    )

    if scan_first and saved_ssids:
        rc, scan_out, _ = _run_netns_cmd(["iw", "dev", wifi_iface, "scan"], timeout=8)
        if rc == 0 and scan_out and scan_out.strip():
            visible = {item["ssid"] for item in _parse_iw_scan_output(scan_out) if item.get("ssid")}
            if visible and not any(s in visible for s in saved_ssids):
                _log_hotspot(f"Saved Wi-Fi ({', '.join(saved_ssids)}) not in range; skipping associate wait.")
                return False

    has_perfient_sta = any(
        os.path.isfile(p)
        for p in [
            "/host-proc/1/root/etc/perfient_wpa_sta.conf",
            f"{HOST_ROOT}/etc/perfient_wpa_sta.conf",
            "/etc/perfient_wpa_sta.conf",
        ]
    )
    has_prev_sta = any(
        os.path.isfile(p)
        for p in [
            "/host-proc/1/root/tmp/perfient_prev_wpa_sta.conf",
            f"{HOST_ROOT}/tmp/perfient_prev_wpa_sta.conf",
            "/tmp/perfient_prev_wpa_sta.conf",
        ]
    )
    has_netplan_sta = bool(_get_host_netplan_wifis()) or any(
        os.path.isfile(p)
        for p in [
            f"/host-proc/1/root/run/netplan/wpa-{wifi_iface}.conf",
            f"{HOST_ROOT}/run/netplan/wpa-{wifi_iface}.conf",
            f"/run/netplan/wpa-{wifi_iface}.conf",
        ]
    )
    nm_present = os.path.isdir("/run/NetworkManager") or os.path.isdir(f"{HOST_ROOT}/run/NetworkManager")

    started = False
    if has_perfient_sta:
        _kill_wireless_daemons(iface=wifi_iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
        _run_host_cmd(
            f"mkdir -p /var/run/wpa_supplicant 2>/dev/null || true; "
            f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(wifi_iface)} -c /etc/perfient_wpa_sta.conf >/dev/null 2>&1 </dev/null || true",
            timeout=6,
        )
        started = True
    elif has_netplan_sta:
        _run_host_cmd(
            f"systemctl start netplan-wpa-{shlex.quote(wifi_iface)}.service 2>/dev/null || netplan apply 2>/dev/null || true",
            timeout=10,
        )
        wrc, wout, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(wifi_iface)} status 2>/dev/null", timeout=3)
        if wrc == 0 and any(st in wout for st in ("wpa_state=COMPLETED", "wpa_state=ASSOCIATING", "wpa_state=4WAY_HANDSHAKE")):
            started = True
        elif has_prev_sta:
            _kill_wireless_daemons(iface=wifi_iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
            _run_host_cmd(
                f"mkdir -p /var/run/wpa_supplicant 2>/dev/null || true; "
                f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(wifi_iface)} -c /tmp/perfient_prev_wpa_sta.conf >/dev/null 2>&1 </dev/null || true",
                timeout=6,
            )
            started = True
    elif has_prev_sta:
        _kill_wireless_daemons(iface=wifi_iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
        _run_host_cmd(
            f"mkdir -p /var/run/wpa_supplicant 2>/dev/null || true; "
            f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(wifi_iface)} -c /tmp/perfient_prev_wpa_sta.conf >/dev/null 2>&1 </dev/null || true",
            timeout=6,
        )
        started = True
    elif nm_present and saved_ssids:
        nm_rc, _, _ = _run_host_cmd(
            f"nmcli dev set {shlex.quote(wifi_iface)} managed yes 2>/dev/null || true; "
            f"nmcli con up {shlex.quote(saved_ssids[0])} 2>/dev/null",
            timeout=12,
        )
        started = (nm_rc == 0)

    if not started and not has_netplan_sta:
        return False

    _run_host_cmd(
        f"networkctl reload 2>/dev/null || true; "
        f"networkctl reconfigure {shlex.quote(wifi_iface)} 2>/dev/null || systemctl restart systemd-networkd 2>/dev/null || true; "
        f"dhclient -1 {shlex.quote(wifi_iface)} 2>/dev/null || true",
        timeout=6,
    )

    ticks = int(max(1, wait_seconds))
    for tick in range(ticks):
        if _has_working_ethernet() or _has_working_wifi(is_ap_active=False):
            _log_hotspot(f"Reconnected to saved network cleanly on {wifi_iface} (tick={tick}).")
            _announce_mdns_identity()
            return True
        if tick in (4, 8):
            _run_host_cmd(
                f"networkctl reconfigure {shlex.quote(wifi_iface)} 2>/dev/null || systemctl restart systemd-networkd 2>/dev/null || true; "
                f"dhclient -1 {shlex.quote(wifi_iface)} 2>/dev/null || true",
                timeout=5,
            )
        time.sleep(1.0)

    return bool(_has_working_ethernet() or _has_working_wifi(is_ap_active=False))


def _probe_saved_wifi_while_hotspot_active() -> bool:
    """While auto-hotspot is active, check Priority 1 Ethernet immediately and periodically probe Priority 2 saved Wi-Fi."""
    global _HOTSPOT_TRANSITION_UNTIL
    if HOTSPOT_MANUAL or time.time() < _WIFI_CONNECTING_UNTIL or time.time() < _HOTSPOT_TRANSITION_UNTIL:
        return False

    # Priority 1: Working Ethernet takes precedence immediately
    if _has_working_ethernet():
        _log_hotspot("Working Ethernet detected during Setup Hotspot; switching to Ethernet.")
        _stop_hotspot_ap(restore_sta=False)
        _announce_mdns_identity()
        return True

    # Priority 2: Check for saved Wi-Fi returning online
    wifi_iface = HOTSPOT_IFACE or _find_wifi_interface() or "wlan0"
    saved_ssids = _get_saved_wifi_ssids(wifi_iface)
    if not saved_ssids and not _has_saved_wifi_config(wifi_iface):
        return False

    # Step A: Prefer non-disruptive AP-mode scan so Hotspot keeps broadcasting uninterrupted if saved SSID is absent
    rc, scan_out, _ = _run_netns_cmd(["iw", "dev", wifi_iface, "scan", "ap-force"], timeout=6)
    if rc == 0 and scan_out and scan_out.strip():
        visible = {item["ssid"] for item in _parse_iw_scan_output(scan_out) if item.get("ssid")}
        matched = [s for s in saved_ssids if s in visible]
        if not matched:
            return False
        if _LAST_CAPTIVE_ACTIVITY_AT > 0 and (time.time() - _LAST_CAPTIVE_ACTIVITY_AT) < 30.0:
            return False
        _log_hotspot(f"Saved Wi-Fi '{matched[0]}' detected during hotspot probe; reconnecting...")
        _HOTSPOT_TRANSITION_UNTIL = time.time() + 25.0
        try:
            _stop_hotspot_ap(restore_sta=False)
            if _try_reconnect_saved_wifi(iface=wifi_iface, wait_seconds=15.0, scan_first=False):
                return True
            _log_hotspot(f"Saved Wi-Fi '{matched[0]}' reconnect did not complete; re-activating Setup Hotspot.")
            _start_hotspot_ap(force=True)
            return False
        finally:
            _HOTSPOT_TRANSITION_UNTIL = 0.0

    # Step B: Driver does not support `scan ap-force`; only probe actively if no hotspot client is connected
    if not _has_hotspot_clients(wifi_iface):
        _log_hotspot("AP-mode scan unsupported; no hotspot clients connected — probing for saved Wi-Fi...")
        _HOTSPOT_TRANSITION_UNTIL = time.time() + 25.0
        try:
            _stop_hotspot_ap(restore_sta=False)
            if _try_reconnect_saved_wifi(iface=wifi_iface, wait_seconds=15.0, scan_first=True):
                return True
            _log_hotspot("No saved Wi-Fi available during idle probe; re-activating Setup Hotspot.")
            _start_hotspot_ap(force=True)
            return False
        finally:
            _HOTSPOT_TRANSITION_UNTIL = 0.0

    return False


_MDNS_RESPONDER_PROC = None

_MDNS_RESPONDER_SCRIPT = r'''#!/usr/bin/env python3
"""Lightweight RFC 6762 mDNS (UDP 5353) & RFC 4795 LLMNR (UDP 5355) responder for perfientbox.local.
Runs inside the host network namespace (--net=/host-proc/1/ns/net) and uses pure-Python fcntl.ioctl
to read active interface IPv4 addresses directly from the Linux kernel.
"""
import fcntl
import ipaddress
import os
import select
import signal
import socket
import struct
import time

MDNS_ADDR = "224.0.0.251"
MDNS_PORT = 5353
LLMNR_ADDR = "224.0.0.252"
LLMNR_PORT = 5355
NAME_LOCAL_BYTES = b"\x0bperfientbox\x05local\x00"
NAME_SHORT_BYTES = b"\x0bperfientbox\x00"
IGNORE_PREFIXES = ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "wg", "zt", "tailscale")


def get_active_ipv4_interfaces():
    """Return list of (iface, ip_str, prefix_len) for active physical host interfaces using pure-Python ioctl."""
    res = []
    ifnames = []
    for p in ("/host-proc/1/net/dev", "/proc/net/dev"):
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f.readlines()[2:]:
                        if ":" in line:
                            ifn = line.split(":", 1)[0].strip()
                            if ifn and not ifn.startswith(IGNORE_PREFIXES) and ifn not in ifnames:
                                ifnames.append(ifn)
                break
            except Exception:
                pass

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for ifn in ifnames:
            try:
                ifreq = struct.pack("256s", ifn[:15].encode("utf-8"))
                flags = struct.unpack("H", fcntl.ioctl(s.fileno(), 0x8913, ifreq)[16:18])[0]
                if not (flags & 0x1):  # IFF_UP
                    continue
                ip_bytes = fcntl.ioctl(s.fileno(), 0x8915, ifreq)[20:24]  # SIOCGIFADDR
                mask_bytes = fcntl.ioctl(s.fileno(), 0x891b, ifreq)[20:24]  # SIOCGIFNETMASK
                ip_s = socket.inet_ntoa(ip_bytes)
                mask_s = socket.inet_ntoa(mask_bytes)
                if ip_s.startswith("127."):
                    continue
                plen = ipaddress.IPv4Network(f"0.0.0.0/{mask_s}").prefixlen
                res.append((ifn, ip_s, plen))
            except Exception:
                continue
    finally:
        s.close()
    return res


def choose_ip_for_peer(peer_ip, ifaces):
    if not ifaces:
        return None
    try:
        peer_obj = ipaddress.ip_address(peer_ip)
        for _, ip_s, plen in ifaces:
            net = ipaddress.ip_network(f"{ip_s}/{plen}", strict=False)
            if peer_obj in net:
                return ip_s
    except Exception:
        pass
    # Prefer non-hotspot station/LAN IP if available
    for _, ip_s, _ in ifaces:
        if ip_s != "192.168.8.1":
            return ip_s
    return ifaces[0][1]


def decode_name(buf, pos):
    labels = []
    jumped = False
    orig_next = pos
    seen = set()
    while pos < len(buf):
        length = buf[pos]
        if length == 0:
            if not jumped:
                orig_next = pos + 1
            break
        if (length & 0xC0) == 0xC0:
            if pos + 1 >= len(buf):
                return "", len(buf)
            if not jumped:
                orig_next = pos + 2
            pos = ((length & 0x3F) << 8) | buf[pos + 1]
            if pos in seen:
                break
            seen.add(pos)
            jumped = True
            continue
        pos += 1
        labels.append(buf[pos:pos + length].decode("utf-8", errors="ignore"))
        pos += length
    return ".".join(labels).lower(), orig_next


def build_gratuitous_announcement(ip_str):
    ip_bytes = socket.inet_aton(ip_str)
    hdr = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0)
    ans = NAME_LOCAL_BYTES + struct.pack("!HHIH", 1, 0x8001, 120, 4) + ip_bytes
    return hdr + ans


def send_announcements(mdns_sock, ifaces):
    if not mdns_sock:
        return
    for _, ip_s, _ in ifaces:
        pkt = build_gratuitous_announcement(ip_s)
        try:
            mdns_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip_s))
            mdns_sock.sendto(pkt, (MDNS_ADDR, MDNS_PORT))
        except Exception:
            pass


def main():
    mdns_sock = None
    try:
        mdns_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        mdns_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                mdns_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except Exception:
                pass
        mdns_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        mdns_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        mdns_sock.bind(("", MDNS_PORT))
    except Exception:
        mdns_sock = None

    llmnr_sock = None
    try:
        llmnr_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        llmnr_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                llmnr_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except Exception:
                pass
        llmnr_sock.bind(("", LLMNR_PORT))
    except Exception:
        llmnr_sock = None

    socks = [s for s in (mdns_sock, llmnr_sock) if s is not None]
    if not socks:
        return

    joined_ips = set()
    last_refresh = 0.0
    force_announce = [True]

    def _on_sighup(signum, frame):
        force_announce[0] = True

    signal.signal(signal.SIGHUP, _on_sighup)

    ifaces = []
    while True:
        now = time.time()
        if force_announce[0] or (now - last_refresh >= 8.0):
            ifaces = get_active_ipv4_interfaces()
            current_ips = {ip_s for _, ip_s, _ in ifaces}
            for _, ip_s, _ in ifaces:
                if ip_s not in joined_ips:
                    if mdns_sock is not None:
                        try:
                            mreq = socket.inet_aton(MDNS_ADDR) + socket.inet_aton(ip_s)
                            mdns_sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                        except Exception:
                            pass
                    if llmnr_sock is not None:
                        try:
                            lreq = socket.inet_aton(LLMNR_ADDR) + socket.inet_aton(ip_s)
                            llmnr_sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, lreq)
                        except Exception:
                            pass
                    joined_ips.add(ip_s)
            if force_announce[0] or current_ips != joined_ips:
                send_announcements(mdns_sock, ifaces)
                force_announce[0] = False
            last_refresh = now

        rlist, _, _ = select.select(socks, [], [], 2.0)
        for s in rlist:
            try:
                data, addr = s.recvfrom(4096)
            except Exception:
                continue
            if len(data) < 12:
                continue
            txid, flags, qdcount, _, _, _ = struct.unpack("!HHHHHH", data[:12])
            if (flags & 0x8000) != 0 or qdcount == 0:
                continue

            is_llmnr = (s is llmnr_sock)
            offset = 12
            for _ in range(qdcount):
                qname, next_pos = decode_name(data, offset)
                if next_pos + 4 > len(data):
                    break
                qtype, qclass = struct.unpack("!HH", data[next_pos:next_pos + 4])
                offset = next_pos + 4
                if qname not in ("perfientbox.local", "perfientbox"):
                    continue

                if not ifaces:
                    ifaces = get_active_ipv4_interfaces()
                best_ip = choose_ip_for_peer(addr[0], ifaces)
                if not best_ip:
                    continue
                ip_bytes = socket.inet_aton(best_ip)
                qname_bytes = NAME_LOCAL_BYTES if qname.endswith(".local") else NAME_SHORT_BYTES

                if is_llmnr:
                    if qtype in (1, 255):
                        resp = (
                            struct.pack("!HHHHHH", txid, 0x8000, 1, 1, 0, 0)
                            + qname_bytes + struct.pack("!HH", qtype, 1)
                            + qname_bytes + struct.pack("!HHIH", 1, 1, 30, 4) + ip_bytes
                        )
                    else:
                        resp = (
                            struct.pack("!HHHHHH", txid, 0x8000, 1, 0, 0, 0)
                            + qname_bytes + struct.pack("!HH", qtype, 1)
                        )
                    try:
                        s.sendto(resp, addr)
                    except Exception:
                        pass
                else:
                    # mDNS query (RFC 6762)
                    if qtype in (1, 255):
                        # 1. Unicast response to requester (supports both QU and legacy unicast resolvers)
                        u_pkt = (
                            struct.pack("!HHHHHH", txid, 0x8400, 1, 1, 0, 0)
                            + qname_bytes + struct.pack("!HH", qtype, 1)
                            + NAME_LOCAL_BYTES + struct.pack("!HHIH", 1, 0x0001, 120, 4) + ip_bytes
                        )
                        try:
                            s.sendto(u_pkt, addr)
                        except Exception:
                            pass
                        # 2. Multicast response with cache-flush bit (RFC 6762)
                        m_pkt = (
                            struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0)
                            + NAME_LOCAL_BYTES + struct.pack("!HHIH", 1, 0x8001, 120, 4) + ip_bytes
                        )
                        try:
                            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, ip_bytes)
                            s.sendto(m_pkt, (MDNS_ADDR, MDNS_PORT))
                        except Exception:
                            pass
                    elif qtype == 28:
                        # IPv6 AAAA query: immediately return NOERROR with 0 AAAA answers + A record in additional
                        # so dual-stack resolvers (Chrome/Android/Windows/Linux) do not wait or fail with NXDOMAIN
                        u_pkt = (
                            struct.pack("!HHHHHH", txid, 0x8400, 1, 0, 0, 1)
                            + qname_bytes + struct.pack("!HH", 28, 1)
                            + NAME_LOCAL_BYTES + struct.pack("!HHIH", 1, 0x0001, 120, 4) + ip_bytes
                        )
                        try:
                            s.sendto(u_pkt, addr)
                        except Exception:
                            pass


if __name__ == "__main__":
    main()
'''


def _ensure_mdns_responder_running():
    """Ensure the built-in host-namespace mDNS/LLMNR responder process is running and signal it to announce."""
    global _MDNS_RESPONDER_PROC
    script_path = "/tmp/perfient_mdns_responder.py"
    try:
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(_MDNS_RESPONDER_SCRIPT)
        os.chmod(script_path, 0o755)
    except Exception as exc:
        logger.debug(f"Could not write mDNS responder script: {exc}")
        return

    if _MDNS_RESPONDER_PROC is not None and _MDNS_RESPONDER_PROC.poll() is None:
        try:
            _MDNS_RESPONDER_PROC.send_signal(signal.SIGHUP)
            return
        except Exception:
            pass

    # Kill any orphaned responder from a previous worker reload
    try:
        subprocess.run(["pkill", "-9", "-f", "[p]erfient_mdns_responder.py"], capture_output=True, timeout=2)
    except Exception:
        pass

    nsenter_bin = shutil.which("nsenter") or "/usr/bin/nsenter"
    if os.path.exists(nsenter_bin) and os.path.exists("/host-proc/1/ns/net"):
        cmd = [nsenter_bin, "--net=/host-proc/1/ns/net", "--", sys.executable, script_path]
    else:
        cmd = [sys.executable, script_path]

    try:
        _MDNS_RESPONDER_PROC = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        _log_hotspot(f"Started host-namespace mDNS/LLMNR responder for perfientbox.local (pid={_MDNS_RESPONDER_PROC.pid})")
    except Exception as exc:
        logger.warning(f"Failed to start mDNS responder: {exc}")


def _announce_mdns_identity():
    """Trigger mDNS announcement of perfientbox.local across all host network interfaces.
    Configures avahi-daemon on the host AND runs the built-in host-namespace
    mDNS/LLMNR responder so perfientbox.local works over both Wi-Fi (wlp4s0) and Ethernet.
    """
    try:
        wifi_iface = _find_wifi_interface() or "wlan0"

        # 1. Ensure host hostname and /etc/hosts are set to perfientbox
        for hpath in ["/host-proc/1/root/etc/hostname", f"{HOST_ROOT}/etc/hostname"]:
            try:
                if os.path.exists(os.path.dirname(hpath)):
                    with open(hpath, "w", encoding="utf-8") as hf:
                        hf.write("perfientbox\n")
            except Exception:
                pass

        # 2. Prevent systemd-resolved from binding UDP 5353/5355 without SO_REUSEADDR
        # (which otherwise blocks avahi-daemon and our mDNS responder with Address already in use)
        for rdir in ["/host-proc/1/root/etc/systemd/resolved.conf.d", f"{HOST_ROOT}/etc/systemd/resolved.conf.d"]:
            try:
                os.makedirs(rdir, exist_ok=True)
                with open(os.path.join(rdir, "perfient-mdns.conf"), "w", encoding="utf-8") as rf:
                    rf.write("[Resolve]\nMulticastDNS=no\nLLMNR=no\n")
            except Exception:
                pass

        # 3. Enable multicast on wireless/LAN interfaces, allow UDP 5353/5355, and refresh systemd-resolved / avahi-daemon
        _, ip_out, _ = _run_host_cmd(
            f"hostnamectl set-hostname perfientbox 2>/dev/null || hostname perfientbox 2>/dev/null || true; "
            f"grep -q 'perfientbox' /etc/hosts 2>/dev/null || echo '127.0.1.1 perfientbox perfientbox.local' >> /etc/hosts; "
            f"ip link set dev {shlex.quote(wifi_iface)} multicast on allmulticast on 2>/dev/null || true; "
            f"iptables -C INPUT -p udp --dport 5353 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p udp --dport 5353 -j ACCEPT 2>/dev/null || true; "
            f"iptables -C INPUT -p udp --dport 5355 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p udp --dport 5355 -j ACCEPT 2>/dev/null || true; "
            f"systemctl restart systemd-resolved 2>/dev/null || true; "
            f"systemctl restart avahi-daemon 2>/dev/null || true; "
            f"ip -4 -o addr show dev {shlex.quote(wifi_iface)} 2>/dev/null || true",
            timeout=6,
        )
        if ip_out and ip_out.strip():
            _log_hotspot(f"Active wireless address for perfientbox.local: {ip_out.strip()}")

        # 4. Ensure built-in host-namespace mDNS/LLMNR responder is running and announces immediately
        _ensure_mdns_responder_running()
        logger.info("perfientbox.local mDNS identity announced across local network.")
    except Exception as exc:
        logger.debug(f"mDNS announce: {exc}")




def _recover_host_network_and_mdns():
    """Ensure host network and mDNS identity (perfientbox.local) are healthy.
    Stops any rogue containerized OpenWrt, flushes conflicting hotspot dnsmasq/hostapd,
    restores saved Wi-Fi station connection if configured, and restarts host avahi-daemon.
    """
    try:
        try:
            from routers.network import _load_routing_settings, _restart_or_stop_openwrt_container, get_openwrt_config_dir
            routing_cfg = _load_routing_settings()
        except (ImportError, AttributeError):
            from routers.network import _restart_or_stop_openwrt_container, get_openwrt_config_dir
            from core.config import DEFAULT_NETWORK_ROUTING
            routing_cfg = server._load_box_settings().get("network_routing") or dict(DEFAULT_NETWORK_ROUTING)

        if routing_cfg.get("mode") not in ("gateway", "repeater"):
            try:
                cfg_dir = get_openwrt_config_dir(create=False)
                if cfg_dir is not None:
                    (cfg_dir / "wireless").write_text("# OpenWrt Wireless Configuration - Disabled\nconfig wifi-device 'radio0'\n\toption type 'mac80211'\n\toption disabled '1'\n", encoding="utf-8")
                    (cfg_dir / "network").write_text("# OpenWrt Network Configuration - Disabled\nconfig interface 'loopback'\n\toption device 'lo'\n\toption proto 'static'\n\toption ipaddr '127.0.0.1'\n\toption netmask '255.0.0.0'\n", encoding="utf-8")
                    (cfg_dir / "dhcp").write_text("# OpenWrt DHCP Configuration - Disabled\n", encoding="utf-8")
            except Exception:
                pass
            _restart_or_stop_openwrt_container("stop")
            # Flush any OpenWrt iptables chains and nftables fw4 on the host to restore normal packet flow
            _run_host_cmd(
                "iptables -F zone_lan_input 2>/dev/null; iptables -F zone_wan_input 2>/dev/null; "
                "iptables -F zone_lan_forward 2>/dev/null; iptables -F zone_wan_forward 2>/dev/null; "
                "iptables -P INPUT ACCEPT 2>/dev/null; iptables -P FORWARD ACCEPT 2>/dev/null; iptables -P OUTPUT ACCEPT 2>/dev/null; "
                "nft delete table inet fw4 2>/dev/null || true",
                timeout=5
            )

        # Kill any rogue hotspot processes and clear any stale AP mode / dead wpa_supplicant socket
        wifi_iface = _find_wifi_interface() or "wlan0"
        _kill_wireless_daemons(iface=None, kill_wpa=False, kill_hostapd=True, kill_dnsmasq=True)
        try:
            subprocess.run(["pkill", "-9", "-f", "[p]erfient_wpa_ap"], capture_output=True, text=True, timeout=2)
        except Exception:
            pass
        _run_host_cmd(
            f"wpa_cli -i {shlex.quote(wifi_iface)} status >/dev/null 2>&1 || ("
            f"rm -rf /var/run/wpa_supplicant/{shlex.quote(wifi_iface)} /run/wpa_supplicant/{shlex.quote(wifi_iface)} 2>/dev/null; "
            f"ip link set dev {shlex.quote(wifi_iface)} down 2>/dev/null; "
            f"ip addr del 192.168.8.1/24 dev {shlex.quote(wifi_iface)} 2>/dev/null; "
            f"iw dev {shlex.quote(wifi_iface)} set type managed 2>/dev/null; "
            f"ip link set dev {shlex.quote(wifi_iface)} up 2>/dev/null"
            f") || true",
            timeout=4,
        )

        # If a saved station wpa_supplicant config exists on the host, ensure STA mode is brought up on boot
        if os.path.isfile("/host-proc/1/root/etc/perfient_wpa_sta.conf") or os.path.isfile(f"{HOST_ROOT}/etc/perfient_wpa_sta.conf") or os.path.isfile("/etc/perfient_wpa_sta.conf"):
            for f in ["/host-proc/1/root/etc/systemd/network/10-perfient-hotspot.network", f"{HOST_ROOT}/etc/systemd/network/10-perfient-hotspot.network", "/etc/systemd/network/10-perfient-hotspot.network"]:
                try:
                    if os.path.isfile(f):
                        os.remove(f)
                except Exception:
                    pass
            sta_network_unit = (
                f"[Match]\n"
                f"Name={wifi_iface}\n\n"
                f"[Link]\n"
                f"Unmanaged=no\n"
                f"Multicast=yes\n\n"
                f"[Network]\n"
                f"DHCP=yes\n"
                f"DNSSEC=no\n"
                f"MulticastDNS=yes\n"
                f"LLMNR=yes\n\n"
                f"[DHCPv4]\n"
                f"RouteMetric=600\n"
                f"SendHostname=yes\n"
                f"Hostname=perfientbox\n"
            )
            for ndir in ["/host-proc/1/root/etc/systemd/network", f"{HOST_ROOT}/etc/systemd/network", "/etc/systemd/network"]:
                if os.path.isdir(ndir):
                    for unit_name in ["05-perfient-wifi-sta.network", "20-perfient-wifi-sta.network"]:
                        try:
                            with open(os.path.join(ndir, unit_name), "w", encoding="utf-8") as nf:
                                nf.write(sta_network_unit)
                        except Exception:
                            pass
            st_rc, st_out, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(wifi_iface)} status 2>/dev/null", timeout=3)
            if st_rc != 0 or "wpa_state=COMPLETED" not in st_out or "mode=AP" in st_out:
                _kill_wireless_daemons(iface=wifi_iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
                _run_host_cmd(
                    f"rfkill unblock wifi 2>/dev/null || true; "
                    f"ip link set dev {shlex.quote(wifi_iface)} down 2>/dev/null || true; "
                    f"iw dev {shlex.quote(wifi_iface)} set type managed 2>/dev/null || true; "
                    f"ip link set dev {shlex.quote(wifi_iface)} up 2>/dev/null || true; "
                    f"wpa_supplicant -B -D nl80211,wext -i {shlex.quote(wifi_iface)} -c /etc/perfient_wpa_sta.conf >/dev/null 2>&1 </dev/null || true; "
                    f"networkctl reload 2>/dev/null || true; networkctl reconfigure {shlex.quote(wifi_iface)} 2>/dev/null || true",
                    timeout=8,
                )
        elif _get_host_netplan_wifis():
            for f in ["/host-proc/1/root/etc/systemd/network/10-perfient-hotspot.network", f"{HOST_ROOT}/etc/systemd/network/10-perfient-hotspot.network", "/etc/systemd/network/10-perfient-hotspot.network"]:
                try:
                    if os.path.isfile(f):
                        os.remove(f)
                except Exception:
                    pass
            _run_host_cmd(
                f"rfkill unblock wifi 2>/dev/null || true; "
                f"systemctl unmask --runtime netplan-wpa-{shlex.quote(wifi_iface)}.service wpa_supplicant@{shlex.quote(wifi_iface)}.service wpa_supplicant.service 2>/dev/null || true; "
                f"systemctl start netplan-wpa-{shlex.quote(wifi_iface)}.service 2>/dev/null || netplan apply 2>/dev/null || true; "
                f"networkctl reload 2>/dev/null || true; networkctl reconfigure {shlex.quote(wifi_iface)} 2>/dev/null || true",
                timeout=8,
            )

        # Re-announce mDNS identity
        _announce_mdns_identity()
    except Exception as exc:
        logger.warning(f"Network recovery error: {exc}")


def _connect_wifi_and_teardown(ssid: str, password: str = "") -> Tuple[bool, str]:
    """Connect to Wi-Fi network, shut down temporary hotspot, and announce mDNS identity.
    Supports Netplan / systemd-networkd / wpa_supplicant natively when NetworkManager/nmcli is not installed.
    Returns (success: bool, error_message: str).
    """
    global _WIFI_CONNECTING_UNTIL
    _WIFI_CONNECTING_UNTIL = time.time() + 40.0
    try:
        # Stop setup AP so the Wi-Fi card can lock onto the target network in station (STA) mode
        _stop_hotspot_ap()
        time.sleep(0.5)

        wifi_iface = _find_wifi_interface() or "wlan0"
        _log_hotspot(f"Connecting interface {wifi_iface} to Wi-Fi SSID '{ssid}'...")

        # Check if nmcli exists on the host
        has_nmcli_rc, _, _ = _run_host_cmd("which nmcli", timeout=3)
        has_nmcli = (has_nmcli_rc == 0)

        connected_ok = False
        last_err = ""

        # Method 1: If NetworkManager / nmcli is installed, use nmcli dev wifi connect
        if has_nmcli:
            cmd = ["nmcli", "dev", "wifi", "connect", ssid]
            if password:
                cmd.extend(["password", password])
            rc, stdout, stderr = _run_host_cmd(cmd, timeout=25)
            if rc == 0:
                connected_ok = True
            else:
                last_err = stderr.strip() or stdout.strip() or f"nmcli returned code {rc}"

        # Method 2: Ubuntu systemd-networkd + wpa_supplicant + Netplan native configuration
        if not connected_ok:
            try:
                _log_hotspot(f"Configuring station wpa_supplicant & systemd-networkd for Wi-Fi SSID '{ssid}' on '{wifi_iface}'...")
                escaped_ssid = ssid.replace('\\', '\\\\').replace('"', '\\"')
                escaped_pass = password.replace('\\', '\\\\').replace('"', '\\"')

                # 1. Remove any hotspot Unmanaged override and write systemd-networkd DHCP unit for wifi_iface
                for f in ["/host-proc/1/root/etc/systemd/network/10-perfient-hotspot.network", f"{HOST_ROOT}/etc/systemd/network/10-perfient-hotspot.network", "/etc/systemd/network/10-perfient-hotspot.network"]:
                    try:
                        if os.path.isfile(f):
                            os.remove(f)
                    except Exception:
                        pass

                sta_network_unit = (
                    f"[Match]\n"
                    f"Name={wifi_iface}\n\n"
                    f"[Link]\n"
                    f"Unmanaged=no\n"
                    f"Multicast=yes\n\n"
                    f"[Network]\n"
                    f"DHCP=yes\n"
                    f"DNSSEC=no\n"
                    f"MulticastDNS=yes\n"
                    f"LLMNR=yes\n\n"
                    f"[DHCPv4]\n"
                    f"RouteMetric=600\n"
                    f"SendHostname=yes\n"
                    f"Hostname=perfientbox\n"
                )
                for ndir in ["/host-proc/1/root/etc/systemd/network", f"{HOST_ROOT}/etc/systemd/network", "/etc/systemd/network"]:
                    if os.path.isdir(ndir):
                        for unit_name in ["05-perfient-wifi-sta.network", "20-perfient-wifi-sta.network"]:
                            try:
                                with open(os.path.join(ndir, unit_name), "w", encoding="utf-8") as nf:
                                    nf.write(sta_network_unit)
                            except Exception:
                                pass

                # 2. Write Netplan YAML for persistence across netplan apply
                netplan_yaml = (
                    f"# Perfient Managed Wi-Fi\n"
                    f"network:\n"
                    f"  version: 2\n"
                    f"  renderer: networkd\n"
                    f"  wifis:\n"
                    f"    {wifi_iface}:\n"
                    f"      dhcp4: true\n"
                    f"      dhcp6: true\n"
                    f"      access-points:\n"
                    f'        "{escaped_ssid}":\n'
                )
                if password:
                    netplan_yaml += f'          password: "{escaped_pass}"\n'
                else:
                    netplan_yaml += "           {}\n"

                for pdir in ["/host-proc/1/root/etc/netplan", f"{HOST_ROOT}/etc/netplan", "/etc/netplan"]:
                    if os.path.isdir(pdir):
                        cfg_path = os.path.join(pdir, "99-perfient-wifi.yaml")
                        try:
                            with open(cfg_path, "w", encoding="utf-8") as f:
                                f.write(netplan_yaml)
                            try:
                                os.chmod(cfg_path, 0o600)
                            except Exception:
                                pass
                        except Exception as wexc:
                            logger.warning(f"Could not write netplan config to {cfg_path}: {wexc}")

                # 3. Write wpa_supplicant station configuration
                if password:
                    wpa_sta_conf = (
                        f"ctrl_interface=/var/run/wpa_supplicant\n"
                        f"ap_scan=1\n\n"
                        f"network={{\n"
                        f'    ssid="{escaped_ssid}"\n'
                        f"    scan_ssid=1\n"
                        f'    psk="{escaped_pass}"\n'
                        f"}}\n"
                    )
                else:
                    wpa_sta_conf = (
                        f"ctrl_interface=/var/run/wpa_supplicant\n"
                        f"ap_scan=1\n\n"
                        f"network={{\n"
                        f'    ssid="{escaped_ssid}"\n'
                        f"    scan_ssid=1\n"
                        f"    key_mgmt=NONE\n"
                        f"}}\n"
                    )

                for wpath in ["/host-proc/1/root/etc/perfient_wpa_sta.conf", f"{HOST_ROOT}/etc/perfient_wpa_sta.conf", "/etc/perfient_wpa_sta.conf"]:
                    try:
                        with open(wpath, "w", encoding="utf-8") as wf:
                            wf.write(wpa_sta_conf)
                        try:
                            os.chmod(wpath, 0o600)
                        except Exception:
                            pass
                    except Exception:
                        pass

                # 4. Cleanly terminate any existing wpa_supplicant/hostapd/dnsmasq and start station wpa_supplicant
                _kill_wireless_daemons(iface=wifi_iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=True)
                start_sta_cmd = (
                    f"rfkill unblock wifi 2>/dev/null; rfkill unblock all 2>/dev/null; "
                    f"ip link set dev {shlex.quote(wifi_iface)} down 2>/dev/null || true; "
                    f"ip addr flush dev {shlex.quote(wifi_iface)} 2>/dev/null || true; "
                    f"iw dev {shlex.quote(wifi_iface)} set type managed 2>/dev/null || true; "
                    f"ip link set dev {shlex.quote(wifi_iface)} up 2>/dev/null || true; "
                    f"rm -f /tmp/perfient_wpa_sta.log 2>/dev/null || true; "
                    f"wpa_supplicant -B -f /tmp/perfient_wpa_sta.log -D nl80211,wext -i {shlex.quote(wifi_iface)} -c /etc/perfient_wpa_sta.conf >/dev/null 2>&1 </dev/null; "
                    f"networkctl reload 2>/dev/null || true; "
                    f"networkctl reconfigure {shlex.quote(wifi_iface)} 2>/dev/null || systemctl restart systemd-networkd 2>/dev/null || true"
                )
                sta_rc, sta_out, sta_err = _run_host_cmd(start_sta_cmd, timeout=10)
                _log_hotspot(f"Started station wpa_supplicant on {wifi_iface} for '{ssid}': rc={sta_rc} {sta_err.strip()}")

                # 5. Poll for association (wpa_state=COMPLETED) and DHCP IPv4 assignment
                associated = False
                last_wpa_state = ""
                for tick in range(22):
                    time.sleep(1.0)
                    wrc, wout, _ = _run_host_cmd(f"wpa_cli -i {shlex.quote(wifi_iface)} status 2>/dev/null", timeout=3)
                    if wrc == 0 and wout:
                        for line in wout.splitlines():
                            if line.startswith("wpa_state="):
                                last_wpa_state = line.split("=", 1)[1].strip()
                                if last_wpa_state == "COMPLETED":
                                    associated = True
                                    break

                    ipc, ip_out, _ = _run_host_cmd(f"ip -4 addr show dev {shlex.quote(wifi_iface)}", timeout=3)
                    if ipc == 0 and "inet " in ip_out and "192.168.8.1" not in ip_out:
                        connected_ok = True
                        _log_hotspot(f"Station {wifi_iface} acquired IPv4 lease on '{ssid}' (tick={tick})")
                        break

                    # If associated with AP but waiting on DHCP, nudge systemd-networkd / dhclient
                    if associated and tick in (2, 6, 11, 16):
                        _log_hotspot(f"Associated with '{ssid}' (tick={tick}), requesting DHCP lease on {wifi_iface}...")
                        _run_host_cmd(
                            f"networkctl reload 2>/dev/null; "
                            f"networkctl reconfigure {shlex.quote(wifi_iface)} 2>/dev/null; "
                            f"systemctl restart systemd-networkd 2>/dev/null; "
                            f"dhclient -1 {shlex.quote(wifi_iface)} 2>/dev/null || true",
                            timeout=6,
                        )

                if not connected_ok and associated:
                    # Associated with AP cleanly; check one last time
                    ipc, ip_out, _ = _run_host_cmd(f"ip -4 addr show dev {shlex.quote(wifi_iface)}", timeout=3)
                    if ipc == 0 and "inet " in ip_out and "192.168.8.1" not in ip_out:
                        connected_ok = True

                if not connected_ok and last_wpa_state and last_wpa_state != "COMPLETED":
                    last_err = f"Wireless authentication failed or timed out (state: {last_wpa_state}). Check SSID and password."
            except Exception as exc:
                last_err = str(exc)

        if connected_ok:
            _log_hotspot(f"Successfully connected to Wi-Fi network '{ssid}' on {wifi_iface}")
            # Persist to box settings
            settings = server._load_box_settings()
            settings["wifi_network"] = {
                "ssid": ssid,
                "connected_at": time.time(),
            }
            server._save_box_settings(settings)
            # Announce mDNS identity
            _announce_mdns_identity()
            return True, ""
        else:
            err_msg = last_err or "Failed to connect to Wi-Fi network. Check SSID and password."
            _log_hotspot(f"Failed to connect to Wi-Fi network '{ssid}': {err_msg}")
            # Clean up failed station config and restore Setup Hotspot if box is completely offline
            for f in ["/host-proc/1/root/etc/perfient_wpa_sta.conf", f"{HOST_ROOT}/etc/perfient_wpa_sta.conf", "/etc/perfient_wpa_sta.conf"]:
                try:
                    if os.path.isfile(f):
                        os.remove(f)
                except Exception:
                    pass
            if not _is_network_connected():
                _log_hotspot("Box is offline after failed Wi-Fi connect; restoring Setup Hotspot...")
                _start_hotspot_ap(force=True)
            return False, err_msg
    finally:
        _WIFI_CONNECTING_UNTIL = 0.0


def _force_delete_wifi_connections_and_disconnect(target_ssid: Optional[str] = None) -> Tuple[bool, List[str], List[str]]:
    """Forcefully delete Wi-Fi connection profiles, disconnect wireless interfaces,
    cycle the Wi-Fi radio to terminate active links/sockets, wipe keyfiles and netplan entries,
    and cleanly restart the network engine (Netplan / systemd-networkd / NetworkManager).
    Returns (success: bool, actions: List[str], errors: List[str]).
    """
    actions = []
    errors = []

    wifi_iface = _find_wifi_interface() or "wlan0"

    # Check if nmcli exists on the host
    has_nmcli_rc, _, _ = _run_host_cmd("which nmcli", timeout=3)
    has_nmcli = (has_nmcli_rc == 0)

    # 1. If nmcli is present, query all NetworkManager connection profiles and delete matching wireless profiles
    if has_nmcli:
        rc, stdout, stderr = _run_host_cmd(["nmcli", "-t", "-f", "UUID,TYPE,NAME", "connection", "show"], timeout=8)
        if rc == 0 and stdout.strip():
            for raw_line in stdout.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                parts = re.split(r'(?<!\\):', line)
                parts = [p.replace(r'\:', ':').strip() for p in parts]
                if len(parts) >= 2:
                    c_uuid = parts[0]
                    c_type = parts[1].lower()
                    c_name = parts[2] if len(parts) > 2 else ""

                    is_wireless = any(k in c_type for k in ["wifi", "wireless", "802-11"])
                    matches_ssid = (not target_ssid) or (target_ssid.lower() in c_name.lower()) or (c_name.lower() in target_ssid.lower())

                    if is_wireless and matches_ssid:
                        _run_host_cmd(["nmcli", "connection", "down", c_uuid], timeout=5)
                        del_rc, _, del_err = _run_host_cmd(["nmcli", "connection", "delete", c_uuid], timeout=5)
                        if c_name:
                            _run_host_cmd(["nmcli", "connection", "delete", "id", c_name], timeout=5)
                        if del_rc == 0:
                            actions.append(f"Deleted NetworkManager profile '{c_name}' ({c_uuid})")
                            logger.info(f"Force-deleted NetworkManager Wi-Fi profile: {c_name} ({c_uuid})")
                        elif del_err.strip():
                            errors.append(f"Could not delete profile '{c_name}': {del_err.strip()}")

        # Check active devices and disconnect Wi-Fi
        rc, stdout, _ = _run_host_cmd(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"], timeout=6)
        if rc == 0 and stdout.strip():
            for raw_line in stdout.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                parts = re.split(r'(?<!\\):', line)
                parts = [p.replace(r'\:', ':').strip() for p in parts]
                if len(parts) >= 2:
                    d_name = parts[0]
                    d_type = parts[1].lower()
                    d_conn = parts[3] if len(parts) > 3 else ""

                    if any(k in d_type for k in ["wifi", "wireless", "802-11"]) or d_name.startswith(("wl", "wlan")):
                        if d_conn and d_conn != "--":
                            _run_host_cmd(["nmcli", "connection", "down", "id", d_conn], timeout=5)
                            _run_host_cmd(["nmcli", "connection", "delete", "id", d_conn], timeout=5)
                        disc_rc, _, disc_err = _run_host_cmd(["nmcli", "dev", "disconnect", d_name], timeout=5)
                        if disc_rc == 0:
                            actions.append(f"Disconnected wireless device '{d_name}'")

    # 2. Cleanly disassociate and stop all systemd wpa_supplicant / netplan-wpa units FIRST
    # so systemd Restart=on-failure does not respawn wpa_supplicant and reconnect to the Wi-Fi network!
    _run_host_cmd(
        f"systemctl stop netplan-wpa-{shlex.quote(wifi_iface)}.service wpa_supplicant@{shlex.quote(wifi_iface)}.service wpa_supplicant.service 2>/dev/null || true; "
        f"systemctl disable netplan-wpa-{shlex.quote(wifi_iface)}.service 2>/dev/null || true; "
        f"rm -f /run/systemd/system/netplan-wpa-*.service "
        f"/run/systemd/system/sys-subsystem-net-devices-*.device.wants/netplan-wpa-*.service "
        f"/run/netplan/wpa-*.conf "
        f"/run/systemd/network/*netplan-{shlex.quote(wifi_iface)}.network "
        f"/var/run/wpa_supplicant/{shlex.quote(wifi_iface)} "
        f"/run/wpa_supplicant/{shlex.quote(wifi_iface)} 2>/dev/null || true; "
        f"systemctl daemon-reload 2>/dev/null || true; "
        f"systemctl reset-failed 2>/dev/null || true",
        timeout=6,
    )
    _kill_wireless_daemons(iface=wifi_iface, kill_wpa=True, kill_hostapd=True, kill_dnsmasq=False)
    actions.append("Stopped netplan-wpa / wpa_supplicant services and cleared runtime configs")

    # 3. Linux Kernel Link Down, Address Flush & Route Flush:
    down_rc, _, down_err = _run_host_cmd(
        f"ip addr flush dev {shlex.quote(wifi_iface)} 2>/dev/null; "
        f"ip route flush dev {shlex.quote(wifi_iface)} 2>/dev/null; "
        f"ip link set dev {shlex.quote(wifi_iface)} down 2>/dev/null",
        timeout=5,
    )
    if down_rc == 0:
        actions.append(f"Severed physical link and flushed IP addresses/routes on {wifi_iface}")
    elif down_err.strip():
        errors.append(f"ip link down: {down_err.strip()}")

    # 4. Physically block Wi-Fi radio briefly via rfkill (and nmcli if available)
    if has_nmcli:
        _run_host_cmd(["nmcli", "radio", "wifi", "off"], timeout=4)
    rf_rc, _, rf_err = _run_host_cmd("rfkill block wifi 2>/dev/null || true", timeout=4)
    if rf_rc == 0:
        actions.append("Blocked Wi-Fi radio via rfkill")
    elif rf_err.strip():
        errors.append(f"rfkill block: {rf_err.strip()}")

    # 5. Remove physical connection keyfiles from all system-connections directories
    keyfile_dirs = [
        f"{HOST_ROOT}/etc/NetworkManager/system-connections",
        "/etc/NetworkManager/system-connections",
        f"{HOST_ROOT}/run/NetworkManager/system-connections",
        "/run/NetworkManager/system-connections",
    ]
    for kdir in keyfile_dirs:
        if os.path.isdir(kdir):
            try:
                for fname in os.listdir(kdir):
                    fpath = os.path.join(kdir, fname)
                    if os.path.isfile(fpath):
                        try:
                            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                                cnt = f.read()
                            is_wifi_file = any(k in cnt for k in ["[wifi]", "type=wifi", "802-11-wireless"])
                            matches_target = (not target_ssid) or (target_ssid.lower() in fname.lower()) or (target_ssid.lower() in cnt.lower())
                            if is_wifi_file and matches_target:
                                os.remove(fpath)
                                actions.append(f"Removed Wi-Fi keyfile: {fname}")
                                logger.info(f"Removed Wi-Fi keyfile: {fpath}")
                        except Exception as exc:
                            errors.append(f"Could not remove keyfile {fname}: {exc}")
            except Exception as exc:
                errors.append(f"Keyfile directory {kdir}: {exc}")

    # 6. Clean up Netplan Wi-Fi configurations and wpa_supplicant config files
    for ndir in ["/host-proc/1/root/etc/netplan", f"{HOST_ROOT}/etc/netplan", "/etc/netplan"]:
        if os.path.isdir(ndir):
            try:
                # Remove dedicated perfient wifi netplan file
                dedicated_cfg = os.path.join(ndir, "99-perfient-wifi.yaml")
                if os.path.isfile(dedicated_cfg):
                    try:
                        os.remove(dedicated_cfg)
                        actions.append(f"Removed Netplan file: {os.path.basename(dedicated_cfg)}")
                    except Exception as dexc:
                        errors.append(f"Could not remove {dedicated_cfg}: {dexc}")

                # Clean any wifis: block from other netplan yaml files so netplan apply never re-adds Wi-Fi
                for nfile in os.listdir(ndir):
                    if nfile.endswith((".yaml", ".yml")):
                        nfpath = os.path.join(ndir, nfile)
                        try:
                            with open(nfpath, "r", encoding="utf-8") as f:
                                nlines = f.readlines()
                            if any(l.strip().startswith("wifis:") for l in nlines):
                                new_lines = []
                                skip_indent = None
                                for line in nlines:
                                    stripped = line.strip()
                                    if stripped.startswith("wifis:"):
                                        skip_indent = len(line) - len(line.lstrip())
                                        continue
                                    if skip_indent is not None:
                                        if not stripped or stripped.startswith("#"):
                                            continue
                                        cur_indent = len(line) - len(line.lstrip())
                                        if cur_indent > skip_indent:
                                            continue
                                        else:
                                            skip_indent = None
                                    new_lines.append(line)
                                with open(nfpath, "w", encoding="utf-8") as f:
                                    f.writelines(new_lines)
                                actions.append(f"Cleaned netplan file: {nfile}")
                        except Exception as exc:
                            errors.append(f"Netplan file {nfile}: {exc}")
            except Exception as exc:
                errors.append(f"Netplan dir {ndir}: {exc}")

    # Remove wpa_supplicant config files and systemd-networkd station config
    for fpath in [
        "/host-proc/1/root/etc/perfient_wpa_sta.conf", f"{HOST_ROOT}/etc/perfient_wpa_sta.conf", "/etc/perfient_wpa_sta.conf",
        "/host-proc/1/root/etc/perfient_wpa_scan.conf", f"{HOST_ROOT}/etc/perfient_wpa_scan.conf", "/etc/perfient_wpa_scan.conf",
        "/host-proc/1/root/etc/systemd/network/05-perfient-wifi-sta.network",
        f"{HOST_ROOT}/etc/systemd/network/05-perfient-wifi-sta.network",
        "/etc/systemd/network/05-perfient-wifi-sta.network",
        "/host-proc/1/root/etc/systemd/network/20-perfient-wifi-sta.network",
        f"{HOST_ROOT}/etc/systemd/network/20-perfient-wifi-sta.network",
        "/etc/systemd/network/20-perfient-wifi-sta.network",
    ]:
        try:
            if os.path.isfile(fpath):
                os.remove(fpath)
                actions.append(f"Removed Wi-Fi config: {os.path.basename(fpath)}")
        except Exception:
            pass

    for wdir in [
        "/host-proc/1/root/etc/wpa_supplicant", f"{HOST_ROOT}/etc/wpa_supplicant", "/etc/wpa_supplicant",
        "/host-proc/1/root/run/netplan", f"{HOST_ROOT}/run/netplan", "/run/netplan",
    ]:
        if os.path.isdir(wdir):
            try:
                for wfile in os.listdir(wdir):
                    if wfile.endswith(".conf"):
                        wfpath = os.path.join(wdir, wfile)
                        try:
                            os.remove(wfpath)
                            actions.append(f"Removed wpa_supplicant config: {wfile}")
                        except Exception:
                            pass
            except Exception:
                pass

    # 7. Reload networkd / Netplan and verify no wpa_supplicant is left running
    _kill_wireless_daemons(iface=wifi_iface, kill_wpa=True, kill_hostapd=False, kill_dnsmasq=False)
    _run_host_cmd(
        f"networkctl reload 2>/dev/null || true; "
        f"netplan generate 2>/dev/null || true; "
        f"ip addr flush dev {shlex.quote(wifi_iface)} 2>/dev/null || true; "
        f"ip route flush dev {shlex.quote(wifi_iface)} 2>/dev/null || true",
        timeout=8,
    )
    actions.append("Reloaded systemd-networkd and flushed wireless routes")

    # If NetworkManager is installed, reload / restart it
    if has_nmcli:
        nm_rc, _, nm_err = _run_host_cmd("systemctl restart NetworkManager 2>/dev/null || nmcli connection reload 2>/dev/null || true", timeout=8)
        if nm_rc == 0:
            actions.append("Reloaded NetworkManager engine")
        elif nm_err.strip():
            errors.append(f"NetworkManager restart: {nm_err.strip()}")

    # 8. Unblock Wi-Fi radio so hotspot or future scans can use it
    time.sleep(0.5)
    _run_host_cmd("rfkill unblock wifi 2>/dev/null; rfkill unblock all 2>/dev/null || true", timeout=4)
    if has_nmcli:
        _run_host_cmd(["nmcli", "radio", "wifi", "on"], timeout=4)
    actions.append("Re-enabled Wi-Fi radio for future connections")

    # 9. Clear from box settings
    settings = server._load_box_settings()
    settings["wifi_network"] = {}
    server._save_box_settings(settings)

    # 10. Flush Avahi/mDNS caches
    _run_host_cmd(["avahi-daemon", "-r"], timeout=3)

    if not actions and errors:
        return False, actions, errors
    return True, actions, errors


def _disconnect_wifi_network(ssid: Optional[str] = None) -> bool:
    """Explicitly disconnect from active Wi-Fi, delete its connection profile, and flush wireless IP."""
    return _force_delete_wifi_connections_and_disconnect(target_ssid=ssid)


def start_network_watchdog():
    """Start background watchdog thread that monitors network and triggers setup hotspot when offline."""
    global _WATCHDOG_STARTED
    if _WATCHDOG_STARTED:
        return
    if os.path.exists("/.dockerenv") and not _has_host_appliance_mounts():
        logger.warning(
            "Skipping hardware network/hotspot watchdog: container is missing host appliance mounts "
            "(/host-proc, /host-sys). On Linux Perfient Box hardware, start with "
            "'-f docker-compose.yml -f docker-compose.appliance.yml'."
        )
        return
    _WATCHDOG_STARTED = True

    def _watchdog_loop():
        global HOTSPOT_ACTIVE
        # Run initial host recovery asynchronously so API server startup is never blocked
        _recover_host_network_and_mdns()

        # Allow initial boot grace period (15 seconds) for DHCP/Ethernet/Wi-Fi to link
        logger.info("Network watchdog starting. Waiting 15s initial boot grace period...")
        time.sleep(15)

        offline_ticks = 0
        last_wifi_probe_at = 0.0
        tried_sta_before_hotspot = False
        while True:
            sleep_secs = 10
            try:
                if HOTSPOT_MANUAL and HOTSPOT_MANUAL_EXPIRES_AT > 0 and time.time() >= HOTSPOT_MANUAL_EXPIRES_AT:
                    _on_manual_hotspot_timeout()
                    time.sleep(5)
                    continue

                if time.time() < _WIFI_CONNECTING_UNTIL or time.time() < _HOTSPOT_TRANSITION_UNTIL:
                    offline_ticks = 0
                    time.sleep(5)
                    continue

                broadcasting = _is_hotspot_broadcasting()
                eth_ok = _has_working_ethernet()
                wifi_ok = _has_working_wifi(is_ap_active=bool(HOTSPOT_ACTIVE or broadcasting))

                # Priority 1 (Working Ethernet) or Priority 2 (Connected Wi-Fi)
                if eth_ok or (wifi_ok and not HOTSPOT_MANUAL):
                    offline_ticks = 0
                    tried_sta_before_hotspot = False
                    if (HOTSPOT_ACTIVE or broadcasting) and not HOTSPOT_MANUAL:
                        tier = "Ethernet" if eth_ok else "Wi-Fi"
                        _log_hotspot(f"Active {tier} connection detected. Tearing down temporary Setup Hotspot.")
                        _stop_hotspot_ap(restore_sta=False)
                        _announce_mdns_identity()
                elif broadcasting:
                    # Priority 3 (Hotspot): maintain 192.168.8.1/24 and periodically probe for Ethernet/saved Wi-Fi
                    HOTSPOT_ACTIVE = True
                    offline_ticks = 0
                    cur_iface = HOTSPOT_IFACE or _find_wifi_interface()
                    if cur_iface:
                        _run_host_cmd(f"ip addr show dev {shlex.quote(cur_iface)} | grep -q '192.168.8.1' || (ip addr replace 192.168.8.1/24 dev {shlex.quote(cur_iface)} && ip link set dev {shlex.quote(cur_iface)} up)", timeout=3)
                    if not HOTSPOT_MANUAL and (time.time() - last_wifi_probe_at) >= HOTSPOT_WIFI_PROBE_INTERVAL_SECONDS:
                        last_wifi_probe_at = time.time()
                        if _probe_saved_wifi_while_hotspot_active():
                            tried_sta_before_hotspot = False
                else:
                    sleep_secs = 5
                    offline_ticks += 1
                    logger.debug(f"Appliance network state: offline (tick={offline_ticks})")
                    # If offline for 2 consecutive checks, try saved Wi-Fi first before falling back to Setup Hotspot
                    if offline_ticks >= 2:
                        if not tried_sta_before_hotspot and _has_saved_wifi_config():
                            tried_sta_before_hotspot = True
                            _log_hotspot("No active Ethernet/Wi-Fi detected; trying saved Wi-Fi before starting Setup Hotspot.")
                            if _try_reconnect_saved_wifi(wait_seconds=12.0, scan_first=True):
                                offline_ticks = 0
                                tried_sta_before_hotspot = False
                                continue
                        _log_hotspot("No network connection detected on Ethernet or Wi-Fi. Activating temporary Setup Hotspot.")
                        _start_hotspot_ap()
                        last_wifi_probe_at = time.time()
                        sleep_secs = 10
            except Exception as exc:
                logger.debug(f"Watchdog check error: {exc}")

            time.sleep(sleep_secs)

    t = threading.Thread(target=_watchdog_loop, daemon=True, name="perfient-network-watchdog")
    t.start()
    logger.info("Background wireless onboarding watchdog thread started.")


# Unauthenticated endpoints for captive portal and setup onboarding
@router.get("/hotspot/status")
def get_hotspot_status():
    """Unauthenticated check of hotspot status and device name for onboarding captive portal."""
    global _LAST_CAPTIVE_ACTIVITY_AT
    _LAST_CAPTIVE_ACTIVITY_AT = time.time()
    short_name = _get_box_short_name()
    is_active = bool(HOTSPOT_ACTIVE and _is_hotspot_broadcasting())
    ssid = (HOTSPOT_SSID or f"Perfient_Setup_{short_name}") if is_active else f"Perfient_Setup_{short_name}"
    return {
        "active": is_active,
        "ssid": ssid,
        "box_name": f"Perfient Box ({short_name})",
        "short_name": short_name,
        "mdns_host": "perfientbox.local",
    }


@router.get("/hotspot/scan")
def hotspot_scan_wifi():
    """Unauthenticated scan of local Wi-Fi networks for captive portal onboarding."""
    global _LAST_CAPTIVE_ACTIVITY_AT
    _LAST_CAPTIVE_ACTIVITY_AT = time.time()
    return _scan_wifi_networks_internal()


@router.post("/hotspot/connect")
def hotspot_connect_wifi(req: NetworkConnectRequest):
    """Unauthenticated captive portal Wi-Fi connection endpoint.
    Saves credentials, returns HTTP response so the captive portal UI can display confirmation,
    and then shuts down setup AP, locks onto the target Wi-Fi network, and announces perfientbox.local.
    """
    global _HOTSPOT_TRANSITION_UNTIL, _WIFI_CONNECTING_UNTIL, _HOTSPOT_PREVIOUS_WIFI, _LAST_CAPTIVE_ACTIVITY_AT
    _LAST_CAPTIVE_ACTIVITY_AT = time.time()
    ssid = req.ssid.strip()
    if not ssid:
        raise HTTPException(status_code=400, detail="SSID cannot be empty.")

    _cancel_manual_hotspot_timer()
    _HOTSPOT_PREVIOUS_WIFI = None
    _HOTSPOT_TRANSITION_UNTIL = 0.0
    _WIFI_CONNECTING_UNTIL = time.time() + 45.0
    _log_hotspot(f"Onboarding: connecting to Wi-Fi '{ssid}' from captive portal")

    def _deferred_captive_connect():
        try:
            time.sleep(1.5)
            _connect_wifi_and_teardown(ssid, req.password)
        except Exception as exc:
            _log_hotspot(f"Captive portal connect error: {exc}")

    threading.Thread(target=_deferred_captive_connect, daemon=True).start()

    return {
        "status": "connected",
        "ssid": ssid,
        "mdns": "http://perfientbox.local",
        "message": f"Box connecting to '{ssid}'. Setup hotspot is shutting down. Access appliance at http://perfientbox.local",
    }


# Authenticated device network endpoints
@router.post("/network/scan")
def scan_wifi_networks(user: str = Depends(get_current_session_user)):
    """Scan for available Wi-Fi networks using real appliance wireless interfaces."""
    return _scan_wifi_networks_internal()


@router.post("/network/connect")
def connect_wifi_network(req: NetworkConnectRequest, user: str = Depends(get_current_session_user)):
    """Connect appliance to a selected Wi-Fi network."""
    global _HOTSPOT_TRANSITION_UNTIL, _HOTSPOT_PREVIOUS_WIFI
    ssid = req.ssid.strip()
    if not ssid:
        raise HTTPException(status_code=400, detail="SSID cannot be empty.")

    _cancel_manual_hotspot_timer()
    _HOTSPOT_PREVIOUS_WIFI = None
    _HOTSPOT_TRANSITION_UNTIL = 0.0
    ok, err_msg = _connect_wifi_and_teardown(ssid, req.password)
    if not ok:
        raise HTTPException(status_code=400, detail=f"Failed to connect to '{ssid}': {err_msg}")

    return {
        "status": "connected",
        "ssid": ssid,
        "message": f"Successfully connected to Wi-Fi network '{ssid}'."
    }


@router.post("/network/disconnect")
def disconnect_wifi_network(req: Optional[NetworkConnectRequest] = None, user: str = Depends(get_current_session_user)):
    """Disconnect appliance from connected Wi-Fi network and forget its connection profile."""
    global HOTSPOT_ACTIVE, HOTSPOT_MANUAL, HOTSPOT_SSID, _HOTSPOT_TRANSITION_UNTIL, _HOTSPOT_PREVIOUS_WIFI
    _cancel_manual_hotspot_timer()
    _HOTSPOT_PREVIOUS_WIFI = None
    target_ssid = req.ssid.strip() if req and req.ssid else None
    if not target_ssid:
        info = _get_network_info()
        target_ssid = info.get("connected_ssid")

    # If Ethernet is NOT connected, disconnecting Wi-Fi will sever the active HTTP connection.
    # Return the response first (and let immediate UI refresh calls complete), then disconnect Wi-Fi and start Setup Hotspot 2s later.
    if not _has_ethernet_carrier():
        hotspot_ssid = HOTSPOT_SSID or _get_hotspot_ssid()
        settings = server._load_box_settings()
        settings["wifi_network"] = {}
        server._save_box_settings(settings)
        _HOTSPOT_TRANSITION_UNTIL = time.time() + 35.0
        HOTSPOT_MANUAL = True
        HOTSPOT_ACTIVE = True
        HOTSPOT_SSID = hotspot_ssid

        def _deferred_disconnect():
            global _HOTSPOT_TRANSITION_UNTIL
            try:
                time.sleep(2.0)
                _force_delete_wifi_connections_and_disconnect(target_ssid=target_ssid)
                _start_hotspot_ap(force=True, manual=True)
            finally:
                _HOTSPOT_TRANSITION_UNTIL = 0.0

        threading.Thread(target=_deferred_disconnect, daemon=True).start()
        return {
            "status": "disconnected",
            "ssid": target_ssid,
            "hotspot_active": True,
            "hotspot_ssid": hotspot_ssid,
            "message": f"Wi-Fi network '{target_ssid or 'connection'}' has been disconnected. Setup hotspot '{hotspot_ssid}' is now broadcasting.",
            "actions": [f"Disconnected '{target_ssid or 'Wi-Fi'}'", f"Setup hotspot '{hotspot_ssid}' is now broadcasting"],
            "errors": None,
        }

    ok, actions, errors = _force_delete_wifi_connections_and_disconnect(target_ssid=target_ssid)
    if not ok:
        err_detail = "; ".join(errors) if errors else f"Failed to disconnect from '{target_ssid or 'Wi-Fi'}'."
        raise HTTPException(status_code=500, detail=f"Disconnect failed: {err_detail}")

    # If the appliance is now completely offline, activate setup hotspot
    if not _is_network_connected():
        hotspot_ok, hotspot_err = _start_hotspot_ap(force=True)
        hotspot_ssid = HOTSPOT_SSID or _get_hotspot_ssid()
        if hotspot_ok:
            actions.append(f"Setup hotspot '{hotspot_ssid}' is now broadcasting")
        elif hotspot_err:
            errors.append(f"Setup hotspot: {hotspot_err}")
    else:
        _announce_mdns_identity()

    hotspot_is_active = bool(HOTSPOT_ACTIVE and _is_hotspot_broadcasting())
    hotspot_ssid = (HOTSPOT_SSID or _get_hotspot_ssid()) if hotspot_is_active else None
    return {
        "status": "disconnected",
        "ssid": target_ssid,
        "hotspot_active": hotspot_is_active,
        "hotspot_ssid": hotspot_ssid,
        "message": f"Wi-Fi network '{target_ssid or 'connection'}' has been disconnected.",
        "actions": actions,
        "errors": errors if errors else None,
    }


@router.post("/network/reset")
def reset_wifi_network(user: str = Depends(get_current_session_user)):
    """Reset all Wi-Fi configurations: wipe all saved Wi-Fi profiles, flush wireless IPs,
    cycle the wireless radio, and restart NetworkManager. The device will disconnect from the local Wi-Fi network
    and will need to be reached via physical Ethernet (LAN) or Perfient Box's Setup Hotspot.
    """
    global HOTSPOT_ACTIVE, HOTSPOT_MANUAL, HOTSPOT_SSID, _HOTSPOT_TRANSITION_UNTIL, _HOTSPOT_PREVIOUS_WIFI
    _cancel_manual_hotspot_timer()
    _HOTSPOT_PREVIOUS_WIFI = None

    # If Ethernet is NOT connected, resetting Wi-Fi will sever the active HTTP connection.
    # Return the response first (and let immediate UI refresh calls complete), then wipe Wi-Fi and start Setup Hotspot 2s later.
    if not _has_ethernet_carrier():
        hotspot_ssid = HOTSPOT_SSID or _get_hotspot_ssid()
        settings = server._load_box_settings()
        settings["wifi_network"] = {}
        server._save_box_settings(settings)
        _HOTSPOT_TRANSITION_UNTIL = time.time() + 35.0
        HOTSPOT_MANUAL = True
        HOTSPOT_ACTIVE = True
        HOTSPOT_SSID = hotspot_ssid

        def _deferred_reset():
            global _HOTSPOT_TRANSITION_UNTIL
            try:
                time.sleep(2.0)
                _force_delete_wifi_connections_and_disconnect(target_ssid=None)
                _start_hotspot_ap(force=True, manual=True)
            finally:
                _HOTSPOT_TRANSITION_UNTIL = 0.0

        threading.Thread(target=_deferred_reset, daemon=True).start()
        return {
            "status": "reset",
            "hotspot_active": True,
            "hotspot_ssid": hotspot_ssid,
            "message": f"Wi-Fi settings have been reset. Setup hotspot '{hotspot_ssid}' is now broadcasting.",
            "actions": ["Removed saved Wi-Fi configurations", f"Setup hotspot '{hotspot_ssid}' is now broadcasting"],
            "errors": None,
        }

    ok, actions, errors = _force_delete_wifi_connections_and_disconnect(target_ssid=None)
    if not ok:
        err_detail = "; ".join(errors) if errors else "Failed to reset Wi-Fi configuration."
        raise HTTPException(status_code=500, detail=f"Wi-Fi reset failed: {err_detail}")

    # If the appliance is now completely offline, activate setup hotspot
    if not _is_network_connected():
        hotspot_ok, hotspot_err = _start_hotspot_ap(force=True)
        hotspot_ssid = HOTSPOT_SSID or _get_hotspot_ssid()
        if hotspot_ok:
            actions.append(f"Setup hotspot '{hotspot_ssid}' is now broadcasting")
        elif hotspot_err:
            errors.append(f"Setup hotspot: {hotspot_err}")
    else:
        _announce_mdns_identity()

    hotspot_is_active = bool(HOTSPOT_ACTIVE and _is_hotspot_broadcasting())
    hotspot_ssid = (HOTSPOT_SSID or _get_hotspot_ssid()) if hotspot_is_active else None
    return {
        "status": "reset",
        "hotspot_active": hotspot_is_active,
        "hotspot_ssid": hotspot_ssid,
        "message": "Wi-Fi settings have been reset. Saved wireless networks removed. You may reach the box via Ethernet (LAN) or Perfient Box's setup hotspot.",
        "actions": actions,
        "errors": errors if errors else None,
    }


def _has_ethernet_carrier() -> bool:
    """Return True if any physical wired Ethernet interface on the host OS has carrier=1 (never container eth0)."""
    nd = _get_host_sys_net_dir()
    if nd and os.path.isdir(nd):
        for ifname in os.listdir(nd):
            if _is_virtual_interface(ifname, nd) or ifname.startswith(("wl", "wlan")):
                continue
            if os.path.isdir(os.path.join(nd, ifname, "wireless")) or os.path.isdir(os.path.join(nd, ifname, "phy80211")):
                continue
            cpath = os.path.join(nd, ifname, "carrier")
            try:
                if os.path.isfile(cpath):
                    with open(cpath, "r", encoding="utf-8") as cf:
                        if cf.read().strip() == "1":
                            return True
            except Exception:
                pass
    return False


@router.post("/network/hotspot/start")
def start_hotspot_endpoint(user: str = Depends(get_current_session_user)):
    """Manually activate temporary setup hotspot."""
    global HOTSPOT_ACTIVE, HOTSPOT_MANUAL, HOTSPOT_SSID, _HOTSPOT_TRANSITION_UNTIL
    ssid = HOTSPOT_SSID or _get_hotspot_ssid()
    prev_wifi = _snapshot_previous_wifi()

    # If Ethernet is NOT connected (user is accessing UI over Wi-Fi on the same single radio),
    # switching the radio from station mode to AP mode severs the current Wi-Fi client link.
    # Return the HTTP response first, then switch the radio to AP mode 1.5s later.
    if not _has_ethernet_carrier() and not _is_hotspot_broadcasting():
        _HOTSPOT_TRANSITION_UNTIL = time.time() + 35.0
        HOTSPOT_MANUAL = True
        HOTSPOT_ACTIVE = True
        HOTSPOT_SSID = ssid
        if prev_wifi:
            _schedule_manual_hotspot_fallback(prev_wifi, HOTSPOT_MANUAL_TIMEOUT_SECONDS)

        def _deferred_ap_start():
            global _HOTSPOT_TRANSITION_UNTIL
            try:
                time.sleep(1.5)
                ok, err_msg = _start_hotspot_ap(force=True, manual=True)
                if not ok and prev_wifi:
                    _restore_previous_wifi_after_hotspot(
                        reason=f"hotspot start failed: {err_msg}",
                        preserve_error=True,
                        previous_wifi=prev_wifi,
                    )
            finally:
                _HOTSPOT_TRANSITION_UNTIL = 0.0

        threading.Thread(target=_deferred_ap_start, daemon=True).start()
        timeout_mins = int(HOTSPOT_MANUAL_TIMEOUT_SECONDS // 60)
        msg = (
            f"Setup hotspot '{ssid}' is now broadcasting. "
            f"Wi-Fi client '{prev_wifi['ssid']}' was disconnected and will automatically restore after {timeout_mins} minutes if unused."
            if prev_wifi
            else f"Setup hotspot '{ssid}' is now broadcasting. (Note: Wi-Fi client connection was disconnected to broadcast the hotspot on the wireless adapter.)"
        )
        return {
            "status": "started",
            "hotspot_active": True,
            "ssid": ssid,
            "timeout_seconds": int(HOTSPOT_MANUAL_TIMEOUT_SECONDS) if prev_wifi else None,
            "fallback_ssid": prev_wifi["ssid"] if prev_wifi else None,
            "message": msg,
        }

    ok, err_msg = _start_hotspot_ap(force=True, manual=True)
    ssid = HOTSPOT_SSID or _get_hotspot_ssid()
    if not ok:
        if prev_wifi:
            _restore_previous_wifi_after_hotspot(
                reason=f"hotspot start failed: {err_msg}",
                preserve_error=True,
                previous_wifi=prev_wifi,
            )
        raise HTTPException(
            status_code=500,
            detail=f"Failed to activate setup hotspot: {err_msg or 'Wi-Fi adapter failed to broadcast AP mode'}",
        )
    if prev_wifi:
        _schedule_manual_hotspot_fallback(prev_wifi, HOTSPOT_MANUAL_TIMEOUT_SECONDS)
    timeout_mins = int(HOTSPOT_MANUAL_TIMEOUT_SECONDS // 60)
    msg = (
        f"Setup hotspot '{ssid}' is now broadcasting. Reverts to Wi-Fi '{prev_wifi['ssid']}' after {timeout_mins} minutes if unused."
        if prev_wifi
        else f"Setup hotspot '{ssid}' is now broadcasting."
    )
    return {
        "status": "started",
        "hotspot_active": True,
        "ssid": ssid,
        "timeout_seconds": int(HOTSPOT_MANUAL_TIMEOUT_SECONDS) if prev_wifi else None,
        "fallback_ssid": prev_wifi["ssid"] if prev_wifi else None,
        "message": msg,
    }


@router.post("/network/hotspot/stop")
def stop_hotspot_endpoint(user: str = Depends(get_current_session_user)):
    """Manually stop temporary setup hotspot."""
    global _HOTSPOT_TRANSITION_UNTIL, _HOTSPOT_PREVIOUS_WIFI
    _HOTSPOT_TRANSITION_UNTIL = 0.0
    _cancel_manual_hotspot_timer()
    prev_wifi = _HOTSPOT_PREVIOUS_WIFI
    _HOTSPOT_PREVIOUS_WIFI = None
    _stop_hotspot_ap(restore_sta=True, previous_wifi=prev_wifi)
    return {
        "status": "stopped",
        "hotspot_active": False,
        "message": "Setup hotspot has been stopped.",
    }


@router.get("/language")
def get_device_language(user: str = Depends(get_current_session_user)):
    """Get active language code and supported languages."""
    settings = server._load_box_settings()
    lang = settings.get("box_language", "en")
    return {
        "language": lang,
        "language_name": SUPPORTED_LANGUAGES.get(lang, "English"),
        "supported_languages": SUPPORTED_LANGUAGES,
    }


@router.put("/language")
def set_device_language(req: LanguageUpdateRequest, user: str = Depends(get_current_session_user)):
    """Update active UI and box language."""
    lang = req.language.strip().lower()
    if lang not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported language code '{lang}'. Supported: {list(SUPPORTED_LANGUAGES.keys())}",
        )
    settings = server._load_box_settings()
    settings["box_language"] = lang
    server._save_box_settings(settings)
    return {
        "status": "language_updated",
        "language": lang,
        "language_name": SUPPORTED_LANGUAGES[lang],
    }


def _format_uptime(seconds: float) -> str:
    mins, sec = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    days, hours = divmod(hours, 24)
    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0:
        parts.append(f"{hours}h")
    parts.append(f"{mins}m")
    return " ".join(parts) if parts else "1m"


def _get_uptime_seconds() -> float:
    for path in [f"{HOST_ROOT}/proc/uptime", "/proc/uptime"]:
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    return float(f.readline().split()[0])
        except Exception:
            pass
    if hasattr(server, "SERVER_START_TIME"):
        return time.time() - server.SERVER_START_TIME
    return 3600.0


def _get_real_cpu_name() -> str:
    for path in [f"{HOST_ROOT}/proc/cpuinfo", "/proc/cpuinfo"]:
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.lower().startswith("model name"):
                            parts = line.split(":", 1)
                            if len(parts) > 1 and parts[1].strip():
                                return parts[1].strip()
        except Exception:
            pass
    for cmd in [["chroot", HOST_ROOT, "lscpu"], ["lscpu"]]:
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if line.startswith("Model name:"):
                        return line.split(":", 1)[1].strip()
        except Exception:
            pass
    proc = platform.processor()
    if proc:
        return proc
    return f"{platform.machine()} CPU"


def _get_real_hardware_model() -> str:
    for base in [f"{HOST_ROOT}/sys/class/dmi/id", "/sys/class/dmi/id"]:
        try:
            prod_file = os.path.join(base, "product_name")
            vend_file = os.path.join(base, "sys_vendor")
            prod = ""
            vend = ""
            if os.path.isfile(prod_file):
                with open(prod_file, "r", encoding="utf-8") as f:
                    prod = f.read().strip()
            if os.path.isfile(vend_file):
                with open(vend_file, "r", encoding="utf-8") as f:
                    vend = f.read().strip()
            if prod or vend:
                if "to be filled" not in prod.lower():
                    name = f"{vend} {prod}".strip() if vend and vend.lower() not in prod.lower() else prod
                    if name:
                        return name
        except Exception:
            pass
    for dt_path in [f"{HOST_ROOT}/sys/firmware/devicetree/base/model", "/sys/firmware/devicetree/base/model"]:
        try:
            if os.path.isfile(dt_path):
                with open(dt_path, "r", encoding="utf-8") as f:
                    m = f.read().strip().rstrip("\x00")
                    if m:
                        return m
        except Exception:
            pass
    return f"Perfient Box ({platform.node()})"


def _get_real_os_info() -> tuple[str, str]:
    for path in [f"{HOST_ROOT}/etc/os-release", "/etc/os-release"]:
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = {}
                    for line in f:
                        if "=" in line:
                            k, v = line.strip().split("=", 1)
                            data[k] = v.strip('"\'')
                    name = data.get("PRETTY_NAME") or data.get("NAME") or "Perfient Core OS"
                    version = data.get("VERSION_ID") or data.get("VERSION") or "2.6.4"
                    return name, version
        except Exception:
            pass
    return "Perfient Core OS", "2.6.4"


@router.get("/about")
def get_device_about(user: str = Depends(get_current_session_user)):
    """Return realtime device hardware specs, OS version, kernel, uptime, and identity."""
    settings = server._load_box_settings()
    node_id = settings.get("p2p_node_id")
    if not node_id:
        for mpath in [f"{HOST_ROOT}/etc/machine-id", "/etc/machine-id"]:
            try:
                if os.path.isfile(mpath):
                    with open(mpath, "r", encoding="utf-8") as f:
                        mid = f.read().strip()
                        if mid:
                            node_id = f"node-{mid[:12]}"
                            break
            except Exception:
                pass
    if not node_id:
        node_id = "node-sovereign-01"

    cores = os.cpu_count() or 8

    # Real RAM
    mem = server._get_memory_usage()
    total_ram = mem.get("total_gb", 16.0)
    used_ram = mem.get("used_gb", 4.2)
    free_ram = mem.get("free_gb", round(max(0.0, total_ram - used_ram), 1))

    # Real Storage
    target_disk = HOST_ROOT if os.path.exists(HOST_ROOT) else (DATA_DIR if os.path.exists(DATA_DIR) else ".")
    disk_info = server._get_disk_usage(target_disk)
    disk_total = disk_info.get("total_gb", 0)
    disk_free = disk_info.get("free_gb", 0)
    disk_used = disk_info.get("used_gb", 0)

    uptime_sec = _get_uptime_seconds()
    cpu_model = _get_real_cpu_name()
    hw_model = _get_real_hardware_model()
    os_name, os_version = _get_real_os_info()

    return {
        "device_name": f"Perfient Box ({platform.node()})",
        "model": hw_model,
        "os_name": os_name,
        "os_version": os_version,
        "kernel": f"{platform.system()} {platform.release()}",
        "architecture": platform.machine() or "x86_64",
        "processor": cpu_model,
        "cpu_cores": cores,
        "ram": {
            "total_gb": total_ram,
            "used_gb": used_ram,
            "free_gb": free_ram,
        },
        "storage": {
            "total_gb": disk_total,
            "free_gb": disk_free,
            "used_gb": disk_used,
        },
        "uptime": _format_uptime(uptime_sec),
        "uptime_seconds": uptime_sec,
        "node_id": node_id,
        "perfient_version": PERFIENT_VERSION,
        "update_status": _query_perfient_updates(force_refresh=False)
    }


PERFIENT_VERSION = os.environ.get("PERFIENT_VERSION", "1.0.0").strip()
UPDATE_STATE_FILE = os.path.join(DATA_DIR, ".perfient", "update_state.json")

_UPDATE_CACHE = {
    "checked_at": 0.0,
    "result": None
}

def _read_update_state() -> dict:
    try:
        if os.path.isfile(UPDATE_STATE_FILE):
            import json
            with open(UPDATE_STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}

def _write_update_state(state: dict):
    try:
        import json
        os.makedirs(os.path.dirname(UPDATE_STATE_FILE), exist_ok=True)
        with open(UPDATE_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        logger.warning(f"Could not write update state: {e}")

def _parse_semver(v: Any) -> list:
    cleaned = re.sub(r'^[^\d]*', '', str(v or "").strip())
    parts = []
    for p in re.split(r'[.\-+_]', cleaned):
        try:
            parts.append(int(p))
        except ValueError:
            break
    return parts or [0]

def _is_newer_version(latest_str: str, current_str: str) -> bool:
    return _parse_semver(latest_str) > _parse_semver(current_str)

def _query_perfient_updates(force_refresh: bool = False) -> dict:
    global _UPDATE_CACHE
    now = time.time()
    cached = _UPDATE_CACHE.get("result")
    ttl = 2 if (isinstance(cached, dict) and cached.get("status") == "in_progress") else 60
    if not force_refresh and cached and (now - _UPDATE_CACHE["checked_at"] < ttl):
        return cached

    try:
        from core.git_updater import check_github_updates

        git_result = check_github_updates(
            force_refresh=force_refresh,
            current_version=PERFIENT_VERSION,
            state_reader=_read_update_state,
            state_file_fallback=UPDATE_STATE_FILE,
        )
        if git_result is not None:
            _UPDATE_CACHE["checked_at"] = now
            _UPDATE_CACHE["result"] = git_result
            return git_result
    except Exception as exc:
        logger.debug("GitHub git update check notice: %s", exc)

    urls = [
        "https://perfient.com/version.json",
        "https://storage.googleapis.com/perfient.com/version.json"
    ]
    data = None
    for url in urls:
        try:
            import requests
            resp = requests.get(url, timeout=3.5)
            if resp.status_code == 200:
                data = resp.json()
                break
        except Exception:
            continue

    is_desktop = os.environ.get("PERFIENT_DESKTOP_MODE") == "1"
    is_mac = platform.system() == "Darwin"
    is_win = platform.system() == "Windows"
    is_arm = platform.machine().lower() in {"arm64", "aarch64"}

    target_key = "box"
    if is_win:
        target_key = "windows"
    elif is_mac:
        target_key = "mac_arm64" if is_arm else "mac_intel"
    elif is_desktop:
        target_key = "windows"

    current_ver = PERFIENT_VERSION
    latest_ver = current_ver
    download_url = ""
    release_notes = ""
    is_up_to_date = True
    app_label = "Perfient Desktop" if is_desktop else "Perfient Box"
    msg = f"{app_label} is up to date (v{current_ver})."

    if data and isinstance(data, dict):
        platforms = data.get("platforms", {})
        plat_info = platforms.get(target_key, {})
        latest_ver = plat_info.get("version") or data.get("version", current_ver)
        download_url = plat_info.get("download_url") or ""
        release_notes = plat_info.get("release_notes") or data.get("release_notes") or ""

        if _is_newer_version(latest_ver, current_ver):
            is_up_to_date = False
            msg = f"A new version of {app_label} (v{latest_ver}) is available to download."
        else:
            is_up_to_date = True
            msg = f"{app_label} is up to date (v{current_ver})."

    # Check for recorded update failure / interruption state
    saved_state = _read_update_state()
    update_error = None
    last_attempted_version = None
    if saved_state.get("status") == "failed":
        update_error = saved_state.get("error", "Update interrupted or failed.")
        last_attempted_version = saved_state.get("target_version")
        msg = f"Update to v{last_attempted_version} was interrupted or failed ({update_error}). Continuing safely on current version (v{current_ver})."

    result = {
        "status": "update_failed" if update_error else ("update_available" if not is_up_to_date else "up_to_date"),
        "current_version": current_ver,
        "latest_version": latest_ver,
        "is_up_to_date": is_up_to_date,
        "update_error": update_error,
        "last_attempted_version": last_attempted_version,
        "rolled_back": saved_state.get("rolled_back", False),
        "download_url": download_url,
        "release_notes": release_notes,
        "target_platform": target_key,
        "channel": "stable",
        "message": msg,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
    }
    _UPDATE_CACHE["checked_at"] = now
    _UPDATE_CACHE["result"] = result
    return result

def _start_update_watchdog():
    if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
        return

    try:
        interval = max(30, int(os.environ.get("PERFIENT_UPDATE_CHECK_INTERVAL_SECONDS", "300")))
    except ValueError:
        interval = 300

    def watchdog_loop():
        time.sleep(15)
        while True:
            try:
                res = _query_perfient_updates(force_refresh=True)
                if not res.get("is_up_to_date"):
                    logger.info(
                        "[Update Watchdog] New update available: %s (%s)",
                        res.get("latest_version"),
                        res.get("source", "release"),
                    )
            except Exception as e:
                logger.debug(f"[Update Watchdog] Background check notice: {e}")
            time.sleep(interval)
    t = threading.Thread(target=watchdog_loop, daemon=True)
    t.start()

try:
    _start_update_watchdog()
except Exception as e:
    logger.warning(f"Could not start update watchdog: {e}")


@router.get("/update-status")
def get_update_status(user: str = Depends(get_current_session_user)):
    """Return cached or current update availability and background upgrade progress."""
    return _query_perfient_updates(force_refresh=False)


@router.post("/check-updates")
def check_for_updates(user: str = Depends(get_current_session_user)):
    """Check GitHub remote (or Perfient release feed fallback) for new changes."""
    return _query_perfient_updates(force_refresh=True)


@router.post("/dismiss-update-error")
def dismiss_update_error(user: str = Depends(get_current_session_user)):
    """Dismisses a recorded update failure notice so the user can re-attempt."""
    from core.git_updater import read_git_update_state, write_git_update_state

    state = read_git_update_state(UPDATE_STATE_FILE) or _read_update_state()
    if state.get("status") == "failed":
        dismissed = {
            "status": "dismissed",
            "target_version": state.get("target_version"),
            "dismissed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _write_update_state(dismissed)
        write_git_update_state(dismissed, via_host_ns=True, state_file_fallback=UPDATE_STATE_FILE)
    global _UPDATE_CACHE
    _UPDATE_CACHE["checked_at"] = 0.0
    _UPDATE_CACHE["result"] = None
    return {"ok": True, "message": "Update error notice dismissed."}


@router.post("/apply-update")
def apply_system_update(user: str = Depends(get_current_session_user)):
    """Pulls latest GitHub changes and rebuilds/restarts in background (or applies release bundle)."""
    global _UPDATE_CACHE
    _UPDATE_CACHE["checked_at"] = 0.0
    _UPDATE_CACHE["result"] = None

    is_desktop = os.environ.get("PERFIENT_DESKTOP_MODE") == "1"
    update_info = _query_perfient_updates(force_refresh=True)
    if update_info.get("status") == "in_progress":
        return {
            "ok": True,
            "desktop": False,
            "source": update_info.get("source", "github"),
            "status": "in_progress",
            "already_running": True,
            "target_commit": update_info.get("latest_commit"),
            "target_version": update_info.get("latest_version"),
            "message": update_info.get("message") or "Update is already running in the background.",
        }

    if update_info.get("is_up_to_date") and update_info.get("status") != "update_failed":
        return {"ok": True, "message": "System is already up to date.", "status": "up_to_date"}

    if update_info.get("source") == "github" and update_info.get("can_auto_update"):
        from core.git_updater import start_background_git_update

        _UPDATE_CACHE["checked_at"] = 0.0
        _UPDATE_CACHE["result"] = None
        return start_background_git_update(
            update_info,
            state_writer=_write_update_state,
            state_file_fallback=UPDATE_STATE_FILE,
            on_complete=lambda: _UPDATE_CACHE.update({"checked_at": 0.0, "result": None}),
        )

    download_url = update_info.get("download_url")
    if not download_url:
        raise HTTPException(status_code=400, detail="No download package found for this device platform.")

    if is_desktop:
        return {
            "ok": True,
            "desktop": True,
            "download_url": download_url,
            "message": f"Download the latest desktop installer (v{update_info.get('latest_version')}) to complete update."
        }

    target_v = update_info.get("latest_version", "unknown")

    def run_upgrade():
        try:
            logger.info(f"Starting firmware update to v{target_v} from {download_url}...")
            _write_update_state({
                "status": "in_progress",
                "target_version": target_v,
                "step": "downloading",
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            })

            import urllib.request
            import tarfile
            tmp_tar = "/tmp/perfient-update.tar.gz"
            tmp_dir = "/tmp/perfient-update-payload"

            # 1. Download
            try:
                urllib.request.urlretrieve(download_url, tmp_tar)
            except Exception as dl_err:
                _write_update_state({
                    "status": "failed",
                    "target_version": target_v,
                    "error": f"Download interrupted: {dl_err}",
                    "rolled_back": False,
                    "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                })
                logger.error(f"Download failed: {dl_err}")
                return

            # 2. Integrity check
            try:
                with tarfile.open(tmp_tar, "r:gz") as tar:
                    tar.getmembers()
            except Exception as tar_err:
                _write_update_state({
                    "status": "failed",
                    "target_version": target_v,
                    "error": f"Package validation failed: archive corrupted ({tar_err})",
                    "rolled_back": False,
                    "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                })
                logger.error(f"Archive corrupted: {tar_err}")
                return

            # 3. Extract payload
            if os.path.exists(tmp_dir):
                shutil.rmtree(tmp_dir, ignore_errors=True)
            os.makedirs(tmp_dir, exist_ok=True)

            with tarfile.open(tmp_tar, "r:gz") as tar:
                tar.extractall(tmp_dir)

            update_script = os.path.join(tmp_dir, "scripts", "update.sh")
            if not os.path.exists(update_script):
                _write_update_state({
                    "status": "failed",
                    "target_version": target_v,
                    "error": "Package missing scripts/update.sh installer script",
                    "rolled_back": False,
                    "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                })
                return

            os.chmod(update_script, 0o755)
            # Run the update script with target version; it will manage its own backup and rollback
            proc = subprocess.Popen(["bash", update_script, target_v])
            proc.wait()

            if proc.returncode != 0:
                logger.warning(f"Update script exited with code {proc.returncode}")
        except Exception as err:
            logger.error(f"Autonomous upgrade error: {err}")
            _write_update_state({
                "status": "failed",
                "target_version": target_v,
                "error": str(err),
                "rolled_back": True,
                "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            })

    threading.Thread(target=run_upgrade, daemon=True).start()
    return {
        "ok": True,
        "desktop": False,
        "message": f"Perfient Box update v{target_v} initiated in background. If any issue occurs, the system will automatically roll back and continue running on v{PERFIENT_VERSION}."
    }
