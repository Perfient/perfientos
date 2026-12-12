"""
Managed Local WhatsApp Bridge Provisioner (WAHA) for PerfientOS Core.
Automatically starts and connects isolated `devlikeapro/waha` Docker containers
on the shared PerfientOS Docker network for one or more WhatsApp accounts.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import socket
import time
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger("perfient.whatsapp_bridge")

BRIDGE_CONTAINER_NAME = "perfient_whatsapp_bridge"
BRIDGE_IMAGE = os.environ.get("PERFIENT_WAHA_IMAGE", "devlikeapro/waha:latest")
BRIDGE_PORT = 3000
BRIDGE_INTERNAL_URL = f"http://{BRIDGE_CONTAINER_NAME}:{BRIDGE_PORT}"
BRIDGE_VOLUME_NAME = "perfient-waha-sessions"
_BUILTIN_DOCKER_NETWORKS = {"bridge", "host", "none"}
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def managed_bridge_names(account_id: str | None = None, use_primary: bool = False) -> tuple[str, str, str]:
    """Return (container_name, volume_name, internal_url) for a WhatsApp account."""
    if use_primary or not account_id:
        return BRIDGE_CONTAINER_NAME, BRIDGE_VOLUME_NAME, BRIDGE_INTERNAL_URL
    safe = re.sub(r"[^a-z0-9]+", "-", str(account_id).lower()).strip("-")[:32] or "acct"
    container_name = f"perfient-waha-{safe}"
    volume_name = f"perfient-waha-sessions-{safe}"
    internal_url = f"http://{container_name}:{BRIDGE_PORT}"
    return container_name, volume_name, internal_url


def _bridge_state_path() -> Path:
    candidates = []
    try:
        from core.config import DATA_DIR
        if DATA_DIR:
            candidates.append(Path(DATA_DIR))
    except Exception:
        pass
    candidates.extend([Path("/app-data"), Path("data")])
    for base in candidates:
        if base.exists() and os.access(base, os.W_OK):
            target = base / ".perfient" / "waha_bridge.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            return target
    fallback = Path("data") / ".perfient" / "waha_bridge.json"
    fallback.parent.mkdir(parents=True, exist_ok=True)
    return fallback


def _load_or_create_bridge_key(container_name: str = BRIDGE_CONTAINER_NAME) -> str:
    """Load persisted WAHA bridge API key for a specific container or generate and persist one."""
    state_file = _bridge_state_path()
    data: dict[str, Any] = {}
    if state_file.is_file():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    keys = data.get("keys")
    if not isinstance(keys, dict):
        keys = {}

    # Backward compatibility with single-key waha_bridge.json layout
    legacy_key = str(data.get("api_key") or "").strip()
    if legacy_key and BRIDGE_CONTAINER_NAME not in keys:
        keys[BRIDGE_CONTAINER_NAME] = legacy_key

    existing = str(keys.get(container_name) or "").strip()
    if existing:
        return existing

    key = secrets.token_hex(24)
    keys[container_name] = key
    data["keys"] = keys
    if container_name == BRIDGE_CONTAINER_NAME or not data.get("api_key"):
        data["api_key"] = key
    try:
        state_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("Could not persist WAHA bridge key to %s: %s", state_file, exc)
    return key


def _find_core_container(docker_client: Any) -> Any | None:
    for ident in (socket.gethostname(), "core_os_backend"):
        if not ident:
            continue
        try:
            return docker_client.containers.get(ident)
        except Exception:
            continue
    return None


def _detect_core_network(docker_client: Any) -> str:
    """Detect or attach a user-defined Docker bridge network shared with core_os_backend."""
    core_container = _find_core_container(docker_client)
    if core_container is not None:
        networks = (core_container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
        for net_name in networks:
            if net_name not in _BUILTIN_DOCKER_NETWORKS and "perfient-apps" in net_name:
                return net_name
        for net_name in networks:
            if net_name not in _BUILTIN_DOCKER_NETWORKS:
                return net_name

    target_net = None
    for net in docker_client.networks.list():
        name = getattr(net, "name", "")
        if name not in _BUILTIN_DOCKER_NETWORKS and ("perfient-apps" in name or name == "perfient-apps"):
            target_net = net
            break

    if target_net is None:
        try:
            target_net = docker_client.networks.create("perfient-apps", driver="bridge")
        except Exception:
            target_net = None

    net_name = getattr(target_net, "name", "perfient-apps")
    if target_net is not None and core_container is not None:
        try:
            target_net.connect(core_container)
        except Exception:
            pass
    return net_name


def _container_network_ip(container: Any, network_name: str) -> str:
    """Return container IPv4 address on the given network (or first non-empty IP)."""
    try:
        nets = ((container.attrs or {}).get("NetworkSettings") or {}).get("Networks") or {}
        if network_name in nets and nets[network_name].get("IPAddress"):
            return str(nets[network_name]["IPAddress"])
        for cfg in nets.values():
            if isinstance(cfg, dict) and cfg.get("IPAddress"):
                return str(cfg["IPAddress"])
    except Exception:
        pass
    return ""


def _container_logs_tail(container: Any, lines: int = 30) -> str:
    try:
        raw = container.logs(tail=lines)
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        return _ANSI_RE.sub("", text).strip()
    except Exception:
        return ""


def _probe_url(url: str, api_key: str, timeout: float = 2.5) -> tuple[bool, str]:
    headers = {"X-Api-Key": api_key} if api_key else {}
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(f"{url.rstrip('/')}/api/sessions", headers=headers)
            if resp.status_code < 500:
                return True, f"HTTP {resp.status_code}"
            return False, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _probe_bridge_candidates(
    container: Any,
    network_name: str,
    api_key: str,
    container_name: str = BRIDGE_CONTAINER_NAME,
    timeout: float = 2.5,
) -> tuple[bool, str, str]:
    """Probe DNS name first, then container IP on the shared Docker network."""
    dns_url = f"http://{container_name}:{BRIDGE_PORT}"
    ok, detail = _probe_url(dns_url, api_key, timeout=timeout)
    if ok:
        return True, dns_url, detail

    ip = _container_network_ip(container, network_name)
    if ip:
        ip_url = f"http://{ip}:{BRIDGE_PORT}"
        ok_ip, detail_ip = _probe_url(ip_url, api_key, timeout=timeout)
        if ok_ip:
            return True, ip_url, detail_ip
        return False, ip_url, f"DNS probe: {detail}; IP probe ({ip_url}): {detail_ip}"

    return False, dns_url, detail


def _has_host_port_binding(container: Any) -> bool:
    try:
        bindings = ((container.attrs or {}).get("HostConfig") or {}).get("PortBindings") or {}
        return bool(bindings.get(f"{BRIDGE_PORT}/tcp"))
    except Exception:
        return False


def _container_needs_recreate(container: Any) -> bool:
    """Return True if an existing bridge container is unhealthy or carries stale config."""
    if getattr(container, "status", "") in {"restarting", "exited", "dead"}:
        return True
    if _has_host_port_binding(container):
        return True
    env_list = ((container.attrs or {}).get("Config") or {}).get("Env") or []
    env_set = set(env_list) if isinstance(env_list, list) else set()
    if "WHATSAPP_DEFAULT_ENGINE=NOWEB" in env_set or "WHATSAPP_RESTART_ALL_SESSIONS=true" in env_set:
        return True
    if any(isinstance(e, str) and e.startswith("WHATSAPP_HOOK_URL=http://core_os_backend") for e in env_set):
        return True
    return False


def _create_bridge_container(
    docker_client: Any,
    target_network: str,
    api_key: str,
    container_name: str = BRIDGE_CONTAINER_NAME,
    volume_name: str = BRIDGE_VOLUME_NAME,
) -> Any:
    try:
        from docker.errors import ImageNotFound
    except ImportError:
        ImageNotFound = Exception

    try:
        docker_client.images.get(BRIDGE_IMAGE)
    except ImageNotFound:
        logger.info("Pulling WAHA image '%s' for local WhatsApp bridge...", BRIDGE_IMAGE)
        docker_client.images.pull(BRIDGE_IMAGE)

    key_hash = hashlib.sha512(api_key.encode("utf-8")).hexdigest()
    env_map = {
        "WAHA_API_KEY": f"sha512:{key_hash}",
    }
    logger.info(
        "Creating managed container '%s' on network '%s' (internal only, no host port binding)",
        container_name,
        target_network,
    )
    return docker_client.containers.run(
        BRIDGE_IMAGE,
        name=container_name,
        detach=True,
        restart_policy={"Name": "unless-stopped"},
        network=target_network,
        environment=env_map,
        volumes={volume_name: {"bind": "/app/.sessions", "mode": "rw"}},
    )


def get_waha_bridge_status(container_name: str = BRIDGE_CONTAINER_NAME) -> dict[str, Any]:
    """Return Docker container and HTTP readiness status for a managed WAHA container."""
    target_name = container_name or BRIDGE_CONTAINER_NAME
    dns_url = f"http://{target_name}:{BRIDGE_PORT}"
    api_key = _load_or_create_bridge_key(target_name)
    try:
        import docker
    except ImportError:
        return {
            "available": False,
            "running": False,
            "ready": False,
            "container_name": target_name,
            "url": dns_url,
            "container_status": "unavailable",
            "detail": "Docker Python SDK is not installed in this environment.",
        }

    try:
        client = docker.from_env(timeout=15)
    except Exception as exc:
        return {
            "available": False,
            "running": False,
            "ready": False,
            "container_name": target_name,
            "url": dns_url,
            "container_status": "unavailable",
            "detail": f"Docker daemon is not reachable: {exc}",
        }

    try:
        target_network = _detect_core_network(client)
        try:
            container = client.containers.get(target_name)
            c_status = container.status
        except Exception:
            return {
                "available": True,
                "running": False,
                "ready": False,
                "container_name": target_name,
                "url": dns_url,
                "container_status": "not_created",
                "detail": f"Built-in WAHA bridge container '{target_name}' has not been started yet.",
            }

        running = c_status == "running"
        if running:
            ready, working_url, probe_detail = _probe_bridge_candidates(
                container, target_network, api_key, container_name=target_name
            )
        else:
            ready, working_url, probe_detail = False, dns_url, "Container stopped"
        return {
            "available": True,
            "running": running,
            "ready": ready,
            "container_name": target_name,
            "url": working_url,
            "api_key": api_key,
            "network": target_network,
            "container_status": c_status,
            "detail": (
                f"Built-in WAHA bridge '{target_name}' is running and ready at {working_url}."
                if ready
                else f"Container status is '{c_status}' ({probe_detail})."
            ),
        }
    finally:
        try:
            client.close()
        except Exception:
            pass


def ensure_waha_bridge(
    wait_seconds: int = 60,
    container_name: str = BRIDGE_CONTAINER_NAME,
    volume_name: str | None = None,
) -> dict[str, Any]:
    """Ensure a managed local WAHA container is running, attached to the core network, and HTTP ready."""
    target_name = container_name or BRIDGE_CONTAINER_NAME
    target_vol = volume_name or (BRIDGE_VOLUME_NAME if target_name == BRIDGE_CONTAINER_NAME else f"{target_name}-sessions")
    dns_url = f"http://{target_name}:{BRIDGE_PORT}"
    api_key = _load_or_create_bridge_key(target_name)

    try:
        import docker
        from docker.errors import NotFound
    except ImportError:
        return {
            "ok": False,
            "status": "unavailable",
            "container_name": target_name,
            "url": dns_url,
            "detail": "Docker SDK is not installed on core_os_backend.",
        }

    try:
        client = docker.from_env(timeout=180)
    except Exception as exc:
        return {
            "ok": False,
            "status": "docker_unreachable",
            "container_name": target_name,
            "url": dns_url,
            "detail": f"Docker socket unavailable ({exc}). Check /var/run/docker.sock mount on perfient-core-os.",
        }

    try:
        target_network = _detect_core_network(client)

        container = None
        try:
            container = client.containers.get(target_name)
        except NotFound:
            container = None

        if container is not None and _container_needs_recreate(container):
            logger.info("Removing unhealthy/stale '%s' container (status=%s)...", target_name, container.status)
            container.remove(force=True)
            container = None

        if container is None:
            container = _create_bridge_container(
                client,
                target_network,
                api_key,
                container_name=target_name,
                volume_name=target_vol,
            )
        else:
            if container.status != "running":
                logger.info("Starting existing container '%s'...", target_name)
                try:
                    container.start()
                except Exception as start_exc:
                    logger.warning(
                        "Failed to start existing '%s' (%s); recreating cleanly...",
                        target_name,
                        start_exc,
                    )
                    container.remove(force=True)
                    container = _create_bridge_container(
                        client,
                        target_network,
                        api_key,
                        container_name=target_name,
                        volume_name=target_vol,
                    )

            attached_nets = ((container.attrs.get("NetworkSettings") or {}).get("Networks") or {}).keys()
            if target_network not in attached_nets:
                try:
                    net_obj = client.networks.get(target_network)
                    net_obj.connect(container)
                except Exception as net_exc:
                    logger.warning("Could not connect %s to %s: %s", target_name, target_network, net_exc)

        deadline = time.time() + max(5, wait_seconds)
        last_probe = "starting"
        last_url = dns_url
        restarting_count = 0

        while time.time() < deadline:
            try:
                container.reload()
            except Exception:
                pass

            if container.status in {"exited", "dead"}:
                tail = _container_logs_tail(container, lines=30)
                return {
                    "ok": False,
                    "status": container.status,
                    "container_name": target_name,
                    "url": dns_url,
                    "network": target_network,
                    "detail": (
                        f"WAHA container '{target_name}' stopped unexpectedly (status: {container.status}). "
                        + (f"Logs: {tail}" if tail else f"Check `docker logs {target_name}`.")
                    ),
                }

            if container.status == "restarting":
                restarting_count += 1
                if restarting_count >= 2:
                    tail = _container_logs_tail(container, lines=30)
                    return {
                        "ok": False,
                        "status": "restarting",
                        "container_name": target_name,
                        "url": dns_url,
                        "network": target_network,
                        "detail": (
                            f"WAHA container '{target_name}' is in a crash loop (status: restarting). "
                            + (f"Logs: {tail}" if tail else f"Check `docker logs {target_name}`.")
                        ),
                    }
            else:
                restarting_count = 0

            ready, working_url, last_probe = _probe_bridge_candidates(
                container, target_network, api_key, container_name=target_name, timeout=2.5
            )
            last_url = working_url
            if ready:
                return {
                    "ok": True,
                    "status": "running",
                    "container_name": target_name,
                    "url": working_url,
                    "api_key": api_key,
                    "network": target_network,
                    "detail": f"Built-in WAHA bridge '{target_name}' is running at {working_url} (network: {target_network}).",
                }
            time.sleep(1.5)

        tail = _container_logs_tail(container, lines=30)
        ip_addr = _container_network_ip(container, target_network)
        return {
            "ok": False,
            "status": "timeout",
            "container_name": target_name,
            "url": last_url,
            "network": target_network,
            "detail": (
                f"WAHA container '{target_name}' (status: {container.status}, network: {target_network}, "
                f"ip: {ip_addr or 'none'}) did not become HTTP ready within {wait_seconds}s. "
                f"Last probe: {last_probe}." + (f" Logs: {tail}" if tail else "")
            ),
        }
    except Exception as exc:
        logger.exception("Failed to provision local WAHA bridge")
        return {
            "ok": False,
            "status": "error",
            "container_name": target_name,
            "url": dns_url,
            "detail": f"Could not start built-in WAHA container: {exc}",
        }
    finally:
        try:
            client.close()
        except Exception:
            pass


def remove_waha_bridge(container_name: str) -> bool:
    """Best-effort removal of a dedicated per-account WAHA container."""
    target_name = str(container_name or "").strip()
    if not target_name.startswith("perfient-waha-"):
        return False
    try:
        import docker
        client = docker.from_env(timeout=15)
    except Exception:
        return False
    try:
        ctr = client.containers.get(target_name)
        ctr.remove(force=True)
        logger.info("Removed dedicated WAHA bridge container '%s'.", target_name)
        return True
    except Exception:
        return False
    finally:
        try:
            client.close()
        except Exception:
            pass
