#!/usr/bin/env python3
"""Interactive and non-interactive environment setup wizard for PerfientOS (Windows/macOS/Linux)."""

from __future__ import annotations

import argparse
import ctypes
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]

MIN_PYTHON_VERSION: tuple[int, int] = (3, 10)
MIN_RECOMMENDED_CPU_CORES: int = 4
MIN_RECOMMENDED_RAM_GB: float = 8.0
IDEAL_LLM_RAM_GB: float = 16.0
MIN_RECOMMENDED_DISK_GB: float = 20.0

MANDATORY_GENERATORS: dict[str, Callable[[], str]] = {
    "SEARXNG_SECRET": lambda: secrets.token_urlsafe(48),
}

AGENT_SECRET_GENERATORS: dict[str, tuple[str, Callable[[], str]]] = {
    "gaia": ("GAIA_API_KEY", lambda: secrets.token_hex(32)),
    "hermes": ("HERMES_API_KEY", lambda: secrets.token_hex(32)),
}

PLACEHOLDER_VALUES: dict[str, set[str]] = {
    "GAIA_API_KEY": {"", "replace-with-a-random-64-character-hex-key"},
    "HERMES_API_KEY": {"", "replace-with-a-random-hermes-key"},
    "SEARXNG_SECRET": {"", "replace-with-a-random-searxng-secret"},
    "FRP_SERVER_ADDR": {"", "your-frp-server.example.com"},
    "FRP_AUTH_TOKEN": {"", "replace-with-your-frp-token"},
}

SUPPORTED_AGENT_RUNTIMES: tuple[str, ...] = (
    "perfient",
    "gaia",
    "hermes",
    "openhands",
)

SUPPORTED_INFERENCE_ENGINES: tuple[str, ...] = (
    "llama-cpp",
    "lemonade",
    "ollama",
    "vllm",
)

PACKAGED_CHAT_MODELS: tuple[str, ...] = (
    "Qwen2.5-VL-7B-Instruct-GGUF",
    "Qwen2.5-Coder-7B-Instruct-GGUF",
    "Gemma-4-E4B-it-GGUF",
)

PACKAGED_EMBEDDING_MODELS: tuple[str, ...] = ("nomic-embed-text-v1.5-GGUF",)

PACKAGED_IMAGE_MODELS: tuple[str, ...] = ("FLUX.1-schnell",)

DEFAULT_VALUES: dict[str, str] = {
    "COOKIE_SECURE": "1",
    "PERFIENT_LOCAL_DOMAIN": "http://perfientbox.local",
    "PERFIENT_PUBLIC_BASE_URL": "",
    "PERFIENT_CUSTOM_APP_DOMAIN": "box.perfient.com",
    "AGENT_RUNTIME": "perfient",
    "GAIA_API_KEY": "",
    "HERMES_API_KEY": "",
    "INFERENCE_ENGINE": "llama-cpp",
    "CHAT_MODEL_NAME": PACKAGED_CHAT_MODELS[0],
    "EMBEDDING_MODEL_NAME": PACKAGED_EMBEDDING_MODELS[0],
    "IMAGE_MODEL": PACKAGED_IMAGE_MODELS[0],
    "FRP_SERVER_ADDR": "",
    "FRP_SERVER_PORT": "7000",
    "FRP_AUTH_TOKEN": "",
    "FRP_SUBDOMAIN": "",
    "FRP_SSH_REMOTE_PORT": "6000",
    "ENABLE_APPLIANCE_WATCHDOGS": "1",
}

KNOWN_KEYS: tuple[str, ...] = (
    "SEARXNG_SECRET",
    "COOKIE_SECURE",
    "PERFIENT_LOCAL_DOMAIN",
    "PERFIENT_PUBLIC_BASE_URL",
    "PERFIENT_CUSTOM_APP_DOMAIN",
    "AGENT_RUNTIME",
    "GAIA_API_KEY",
    "HERMES_API_KEY",
    "INFERENCE_ENGINE",
    "CHAT_MODEL_NAME",
    "EMBEDDING_MODEL_NAME",
    "IMAGE_MODEL",
    "FRP_SERVER_ADDR",
    "FRP_SERVER_PORT",
    "FRP_AUTH_TOKEN",
    "FRP_SUBDOMAIN",
    "FRP_SSH_REMOTE_PORT",
    "ENABLE_APPLIANCE_WATCHDOGS",
)

SECRET_KEYS: set[str] = {
    "SEARXNG_SECRET",
    "GAIA_API_KEY",
    "HERMES_API_KEY",
    "FRP_AUTH_TOKEN",
}
SUBDOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")


def _safe_chmod(path: Path, mode: int) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE entries from an existing .env file."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw_line:
            continue
        key, val = raw_line.split("=", 1)
        clean_key = key.strip()
        clean_val = val.strip()
        if len(clean_val) >= 2 and clean_val[0] == clean_val[-1] and clean_val[0] in {'"', "'"}:
            clean_val = clean_val[1:-1]
        if clean_key:
            values[clean_key] = clean_val
    return values


def mask_secret(value: str) -> str:
    """Return a redacted preview of sensitive credentials for console display."""
    if not value:
        return "(not set)"
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}****{value[-4:]}"


def _clean_single_line(raw: str) -> str:
    return raw.replace("\r", "").replace("\n", "").strip()


def _validate_port(raw: str) -> tuple[bool, str]:
    val = raw.strip()
    try:
        port = int(val)
    except ValueError:
        return False, "Enter a valid TCP port number (1-65535)."
    if 1 <= port <= 65535:
        return True, str(port)
    return False, "Port must be between 1 and 65535."


def _validate_url(raw: str, *, allow_empty: bool = True) -> tuple[bool, str]:
    val = raw.strip().rstrip("/")
    if not val:
        if allow_empty:
            return True, ""
        return False, "URL cannot be empty."
    parsed = urlparse(val)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False, "Enter a full http:// or https:// URL (e.g. https://mybox.example.com)."
    return True, val


def _validate_domain(raw: str) -> tuple[bool, str]:
    val = raw.strip().lstrip(".").lower()
    if not val or "." not in val or not DOMAIN_RE.fullmatch(val):
        return False, "Enter a valid base domain such as box.perfient.com or example.com."
    return True, val


def _validate_subdomain(raw: str) -> tuple[bool, str]:
    val = raw.strip().lower()
    if not val:
        return True, ""
    if not SUBDOMAIN_RE.fullmatch(val):
        return False, "Subdomain may only contain lowercase letters, digits, and hyphens."
    return True, val


def _validate_agent_runtime(raw: str) -> tuple[bool, str]:
    val = raw.strip().lower()
    if val in SUPPORTED_AGENT_RUNTIMES:
        return True, val
    return False, f"Choose one of: {', '.join(SUPPORTED_AGENT_RUNTIMES)}."


def _validate_inference_engine(raw: str) -> tuple[bool, str]:
    val = raw.strip().lower()
    if val in SUPPORTED_INFERENCE_ENGINES:
        return True, val
    return False, f"Choose one of: {', '.join(SUPPORTED_INFERENCE_ENGINES)}."


def _read_input(input_fn: Callable[[str], str], prompt: str) -> str:
    try:
        return _clean_single_line(input_fn(prompt))
    except EOFError:
        return ""


def _prompt_value(
    *,
    label: str,
    default: str,
    input_fn: Callable[[str], str],
    print_fn: Callable[..., None],
    validator: Optional[Callable[[str], tuple[bool, str]]] = None,
    secret: bool = False,
    allow_clear: bool = False,
    required: bool = False,
    placeholder_set: Optional[set[str]] = None,
) -> str:
    placeholder_set = placeholder_set or set()
    while True:
        shown_default = mask_secret(default) if secret else (default if default else "empty")
        clear_hint = " ('-' to clear)" if allow_clear and default else ""
        raw = _read_input(input_fn, f"  {label} [{shown_default}]{clear_hint}: ")

        if allow_clear and raw == "-":
            return ""

        candidate = raw if raw else default
        if candidate in placeholder_set:
            print_fn("    Please enter a real value instead of a placeholder.")
            continue
        if required and not candidate:
            print_fn("    This value is required.")
            continue
        if validator is not None:
            ok, normalized = validator(candidate)
            if not ok:
                print_fn(f"    Invalid input: {normalized}")
                continue
            return normalized
        return candidate


def _prompt_yes_no(
    question: str,
    *,
    default: bool,
    input_fn: Callable[[str], str],
    print_fn: Callable[..., None],
) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        raw = _read_input(input_fn, f"{question} [{hint}]: ").lower()
        if not raw:
            return default
        if raw in {"y", "yes"}:
            return True
        if raw in {"n", "no"}:
            return False
        print_fn("  Please enter y or n.")


def build_env_content(values: dict[str, str], extra_custom: Optional[dict[str, str]] = None) -> str:
    """Render all PerfientOS environment variables into a structured .env file."""
    lines = [
        "# PerfientOS Environment Configuration",
        "# Generated by scripts/setup.py — keep this file private and out of version control.",
        "",
        "# === Optional Auto-Generated Service Secrets (also configurable in App Hub -> Plugins -> SearXNG) ===",
        f"SEARXNG_SECRET={values.get('SEARXNG_SECRET', '')}",
        "",
        "# === Core Access, Domains & Security (Optional) ===",
        f"COOKIE_SECURE={values.get('COOKIE_SECURE', '1')}",
        f"PERFIENT_LOCAL_DOMAIN={values.get('PERFIENT_LOCAL_DOMAIN', 'http://perfientbox.local')}",
        f"PERFIENT_PUBLIC_BASE_URL={values.get('PERFIENT_PUBLIC_BASE_URL', '')}",
        f"PERFIENT_CUSTOM_APP_DOMAIN={values.get('PERFIENT_CUSTOM_APP_DOMAIN', 'box.perfient.com')}",
        "",
        "# === AI Agent Runtime (Optional — Apache/MIT open-source agents under data/agents/) ===",
        f"AGENT_RUNTIME={values.get('AGENT_RUNTIME', 'perfient')}",
        f"GAIA_API_KEY={values.get('GAIA_API_KEY', '')}",
        f"HERMES_API_KEY={values.get('HERMES_API_KEY', '')}",
        "",
        "# === AI Inference Engine & Packaged Local Models (Optional) ===",
        f"INFERENCE_ENGINE={values.get('INFERENCE_ENGINE', 'llama-cpp')}",
        f"CHAT_MODEL_NAME={values.get('CHAT_MODEL_NAME', PACKAGED_CHAT_MODELS[0])}",
        f"EMBEDDING_MODEL_NAME={values.get('EMBEDDING_MODEL_NAME', PACKAGED_EMBEDDING_MODELS[0])}",
        f"IMAGE_MODEL={values.get('IMAGE_MODEL', PACKAGED_IMAGE_MODELS[0])}",
        "",
        "# === Remote Tunnel & Cloud Backup - FRP (Optional, used with --profile tunnel) ===",
        f"FRP_SERVER_ADDR={values.get('FRP_SERVER_ADDR', '')}",
        f"FRP_SERVER_PORT={values.get('FRP_SERVER_PORT', '7000')}",
        f"FRP_AUTH_TOKEN={values.get('FRP_AUTH_TOKEN', '')}",
        f"FRP_SUBDOMAIN={values.get('FRP_SUBDOMAIN', '')}",
        f"FRP_SSH_REMOTE_PORT={values.get('FRP_SSH_REMOTE_PORT', '6000')}",
        "",
        "# === Deployment Mode (Optional) ===",
        f"ENABLE_APPLIANCE_WATCHDOGS={values.get('ENABLE_APPLIANCE_WATCHDOGS', '1')}",
    ]
    if extra_custom:
        lines.extend(["", "# === Custom User Variables (Preserved) ==="])
        for key, val in extra_custom.items():
            lines.append(f"{key}={_clean_single_line(val)}")
    return "\n".join(lines).rstrip() + "\n"


def write_env_file(env_path: Path, content: str) -> None:
    """Atomically persist .env with restricted permissions on POSIX hosts."""
    env_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".env.", dir=str(env_path.parent), text=True)
    try:
        if os.name != "nt" and hasattr(os, "fchmod"):
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temp_name, env_path)
        _safe_chmod(env_path, 0o600)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _get_local_host_ips() -> set[str]:
    """Return IP addresses belonging to this machine for LAN mDNS conflict detection."""
    local_ips: set[str] = {"127.0.0.1", "::1"}
    try:
        hostname = socket.gethostname()
        for ip in socket.gethostbyname_ex(hostname)[2]:
            if ip:
                local_ips.add(ip)
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.5)
            sock.connect(("192.0.2.1", 80))
            local_ip = sock.getsockname()[0]
            if local_ip:
                local_ips.add(local_ip)
    except OSError:
        pass
    return local_ips


def _is_local_hostname_available(
    hostname: str,
    *,
    resolver: Callable[..., list[Any]] = socket.getaddrinfo,
    local_ips_fn: Callable[[], set[str]] = _get_local_host_ips,
) -> bool:
    """Return True if hostname is unbound or resolves only to this local machine."""
    host = (hostname or "").strip().lower().rstrip(".")
    if not host or host in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        infos = resolver(host, None)
    except (socket.gaierror, OSError):
        return True
    resolved_ips = {info[4][0] for info in infos if info and len(info) >= 5 and info[4]}
    if not resolved_ips:
        return True
    return resolved_ips.issubset(local_ips_fn())


def _suggest_available_local_domain(
    base_name: str = "perfientbox",
    tld: str = "local",
    max_index: int = 50,
    *,
    availability_fn: Callable[[str], bool] = _is_local_hostname_available,
) -> str:
    """Find the first unused local domain (perfientbox.local, perfientbox2.local, ...)."""
    for idx in range(1, max_index + 1):
        suffix = "" if idx == 1 else str(idx)
        host = f"{base_name}{suffix}.{tld}"
        if availability_fn(host):
            return f"http://{host}"
    return f"http://{base_name}.{tld}"


def _classify_gpu_type(gpu_info: str) -> str:
    """Normalize detected accelerator string into 'amd', 'nvidia', 'apple', or 'cpu'."""
    lowered = (gpu_info or "").lower()
    if "amd" in lowered or "/dev/kfd" in lowered:
        return "amd"
    if "nvidia" in lowered:
        return "nvidia"
    if "apple silicon" in lowered:
        return "apple"
    return "cpu"


def _recommended_inference_engine(gpu_type: Optional[str]) -> tuple[str, str]:
    """Return (engine_id, explanation) tuned for the detected accelerator."""
    kind = (gpu_type or "cpu").strip().lower()
    if kind == "amd":
        return (
            "lemonade",
            "AMD ROCm/Vulkan GPU detected in pre-check — 'lemonade' is recommended for AMD GPU acceleration.",
        )
    if kind == "nvidia":
        return (
            "vllm",
            "NVIDIA GPU detected in pre-check — 'vllm' (or 'ollama') is recommended for CUDA GPU acceleration.",
        )
    if kind == "apple":
        return (
            "llama-cpp",
            "Apple Silicon unified memory detected in pre-check — 'llama-cpp' (or 'ollama') is recommended for optimal performance.",
        )
    return (
        "llama-cpp",
        "No dedicated GPU detected (CPU mode) — 'llama-cpp' is recommended for lightweight local inference.",
    )


def _compose_overlay_path(
    kind: str,
    name: str,
    *,
    gpu_type: Optional[str] = None,
    root: Path = ROOT,
) -> str:
    """Select AMD GPU compose overlay automatically when available and AMD GPU is detected."""
    if (gpu_type or "").strip().lower() == "amd":
        amd_rel = f"data/{kind}/{name}/docker-compose.amd-gpu.yml"
        if (root / amd_rel).is_file():
            return amd_rel
    return f"data/{kind}/{name}/docker-compose.yml"


def compose_command_for(
    values: dict[str, str],
    *,
    appliance: bool = False,
    gpu_type: Optional[str] = None,
    root: Path = ROOT,
) -> str:
    """Build the recommended docker compose launch command for the chosen config."""
    engine = (values.get("INFERENCE_ENGINE") or "llama-cpp").strip().lower()
    agent = (values.get("AGENT_RUNTIME") or "perfient").strip().lower()
    if agent == "native":
        agent = "perfient"

    overlays: list[str] = []

    def _add_overlay(flag: str) -> None:
        if flag not in overlays:
            overlays.append(flag)

    if appliance:
        _add_overlay("-f docker-compose.appliance.yml")
    if engine in SUPPORTED_INFERENCE_ENGINES:
        _add_overlay(f"-f {_compose_overlay_path('inference', engine, gpu_type=gpu_type, root=root)}")
    if agent in {"gaia", "hermes", "openhands"}:
        _add_overlay(f"-f {_compose_overlay_path('agents', agent, gpu_type=gpu_type, root=root)}")

    parts = ["docker compose"]
    if overlays:
        parts.append("-f docker-compose.yml")
        parts.extend(overlays)
    if values.get("FRP_SERVER_ADDR", "").strip():
        parts.append("--profile tunnel")
    parts.append("up -d --build")
    return " ".join(parts)


def _initial_values(
    existing: dict[str, str],
    *,
    force_regenerate_secrets: bool,
    appliance: bool,
    availability_fn: Callable[[str], bool] = _is_local_hostname_available,
    gpu_type: Optional[str] = None,
) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, generate in MANDATORY_GENERATORS.items():
        current = existing.get(key, "").strip()
        if force_regenerate_secrets or current in PLACEHOLDER_VALUES[key]:
            values[key] = generate()
        else:
            values[key] = current

    legacy_aliases = {
        "IMAGE_MODEL": ("LEMONADE_IMAGE_MODEL",),
    }
    for key, default_val in DEFAULT_VALUES.items():
        if key in MANDATORY_GENERATORS:
            continue
        current = existing.get(key)
        if current is None or not current.strip():
            for legacy_key in legacy_aliases.get(key, ()):
                legacy_val = existing.get(legacy_key)
                if legacy_val is not None and legacy_val.strip():
                    current = legacy_val
                    break
        if current is None:
            values[key] = default_val
        elif key in PLACEHOLDER_VALUES and current.strip() in PLACEHOLDER_VALUES[key]:
            values[key] = ""
        else:
            values[key] = current.strip()

    if not existing.get("PERFIENT_LOCAL_DOMAIN", "").strip():
        values["PERFIENT_LOCAL_DOMAIN"] = _suggest_available_local_domain(
            availability_fn=availability_fn,
        )

    agent_runtime = (values.get("AGENT_RUNTIME") or "perfient").strip().lower()
    if agent_runtime == "native" or agent_runtime not in SUPPORTED_AGENT_RUNTIMES:
        agent_runtime = "perfient"
    values["AGENT_RUNTIME"] = agent_runtime

    inference_engine = (values.get("INFERENCE_ENGINE") or "").strip().lower()
    if not existing.get("INFERENCE_ENGINE", "").strip() and gpu_type:
        inference_engine = _recommended_inference_engine(gpu_type)[0]
    if inference_engine not in SUPPORTED_INFERENCE_ENGINES:
        inference_engine = _recommended_inference_engine(gpu_type)[0]
    values["INFERENCE_ENGINE"] = inference_engine

    if agent_runtime in AGENT_SECRET_GENERATORS:
        secret_key, generate = AGENT_SECRET_GENERATORS[agent_runtime]
        current_secret = values.get(secret_key, "").strip()
        if force_regenerate_secrets or current_secret in PLACEHOLDER_VALUES[secret_key]:
            values[secret_key] = generate()

    values["ENABLE_APPLIANCE_WATCHDOGS"] = (existing.get("ENABLE_APPLIANCE_WATCHDOGS") or "1").strip() or "1"

    _normalize_remote_domain_values(values)
    return values


def _infer_subdomain_from_public_url(public_url: str, custom_domain: str) -> str:
    """Return single-label subdomain prefix if public_url sits directly under custom_domain."""
    pub_host = (urlparse(public_url).hostname or "").strip().lower() if public_url else ""
    base_dom = custom_domain.strip().lstrip(".").lower()
    if pub_host and base_dom and pub_host.endswith(f".{base_dom}"):
        prefix = pub_host[: -len(base_dom) - 1]
        if "." not in prefix and SUBDOMAIN_RE.fullmatch(prefix):
            return prefix
    return ""


def _normalize_remote_domain_values(values: dict[str, str]) -> None:
    """Migrate single-label PERFIENT_CUSTOM_APP_DOMAIN (e.g. 'alpha') into FRP_SUBDOMAIN."""
    custom_domain = (values.get("PERFIENT_CUSTOM_APP_DOMAIN") or "").strip().lstrip(".").lower()
    frp_subdomain = (values.get("FRP_SUBDOMAIN") or "").strip().lower()
    public_url = (values.get("PERFIENT_PUBLIC_BASE_URL") or "").strip().rstrip("/")
    parsed_pub = urlparse(public_url if "://" in public_url else f"https://{public_url}") if public_url else None
    public_host = (parsed_pub.hostname or "").strip().lower() if parsed_pub else ""

    if custom_domain and "." not in custom_domain:
        if not frp_subdomain and SUBDOMAIN_RE.fullmatch(custom_domain):
            frp_subdomain = custom_domain
        if public_host and "." in public_host:
            if frp_subdomain and public_host.startswith(f"{frp_subdomain}."):
                cand = public_host[len(frp_subdomain) + 1 :]
                custom_domain = cand if "." in cand else DEFAULT_VALUES["PERFIENT_CUSTOM_APP_DOMAIN"]
            elif public_host != frp_subdomain:
                custom_domain = public_host
            else:
                custom_domain = DEFAULT_VALUES["PERFIENT_CUSTOM_APP_DOMAIN"]
        else:
            custom_domain = DEFAULT_VALUES["PERFIENT_CUSTOM_APP_DOMAIN"]
    elif not custom_domain:
        custom_domain = DEFAULT_VALUES["PERFIENT_CUSTOM_APP_DOMAIN"]

    if frp_subdomain and custom_domain.startswith(f"{frp_subdomain}."):
        remainder = custom_domain[len(frp_subdomain) + 1 :]
        if "." in remainder:
            custom_domain = remainder

    values["FRP_SUBDOMAIN"] = frp_subdomain
    values["PERFIENT_CUSTOM_APP_DOMAIN"] = custom_domain

    if frp_subdomain and public_host in {custom_domain, frp_subdomain}:
        scheme = (parsed_pub.scheme or "https") if parsed_pub else "https"
        port = f":{parsed_pub.port}" if parsed_pub and parsed_pub.port else ""
        values["PERFIENT_PUBLIC_BASE_URL"] = f"{scheme}://{frp_subdomain}.{custom_domain}{port}"


def _derive_custom_app_domain(public_url: str, frp_subdomain: str, fallback: str = "box.perfient.com") -> str:
    """Derive PERFIENT_CUSTOM_APP_DOMAIN automatically from a public URL without prompting."""
    if not public_url:
        return fallback
    host = (urlparse(public_url).hostname or "").strip().lower()
    if not host or "." not in host:
        return fallback
    sub = (frp_subdomain or "").strip().lower()
    if sub and host.startswith(f"{sub}."):
        remainder = host[len(sub) + 1 :]
        if "." in remainder:
            return remainder
    return host


def _prompt_local_domain(
    default_url: str,
    *,
    input_fn: Callable[[str], str],
    print_fn: Callable[..., None],
    availability_fn: Callable[[str], bool] = _is_local_hostname_available,
) -> str:
    """Prompt for PERFIENT_LOCAL_DOMAIN, validate URL format, and confirm LAN availability."""
    current_default = default_url or _suggest_available_local_domain(availability_fn=availability_fn)
    while True:
        candidate = _prompt_value(
            label="PERFIENT_LOCAL_DOMAIN (local network URL; auto-checked for availability)",
            default=current_default,
            input_fn=input_fn,
            print_fn=print_fn,
            validator=lambda v: _validate_url(v, allow_empty=False),
        )
        host = (urlparse(candidate).hostname or "").strip().lower()
        if availability_fn(host):
            print_fn(f"    Confirmed: {candidate} is available on the local network.")
            return candidate
        suggested = _suggest_available_local_domain(availability_fn=availability_fn)
        print_fn(f"    Notice: Hostname '{host}' appears to be in use by another device on the local network.")
        if _prompt_yes_no(
            f"Use {candidate} anyway (or choose N to switch to suggested {suggested})?",
            default=False,
            input_fn=input_fn,
            print_fn=print_fn,
        ):
            return candidate
        current_default = suggested


def run_setup(
    env_path: Path,
    *,
    non_interactive: bool = False,
    force_regenerate_secrets: bool = False,
    appliance: bool = False,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[..., None] = print,
    availability_fn: Callable[[str], bool] = _is_local_hostname_available,
    gpu_type: Optional[str] = None,
) -> dict[str, str]:
    """Collect mandatory and optional PerfientOS env vars and write .env."""
    existing = parse_env_file(env_path)
    legacy_migrated_keys = {"LEMONADE_IMAGE_MODEL"}
    extra_custom = {
        k: v for k, v in existing.items() if k not in KNOWN_KEYS and k not in legacy_migrated_keys
    }
    values = _initial_values(
        existing,
        force_regenerate_secrets=force_regenerate_secrets,
        appliance=appliance,
        availability_fn=availability_fn,
        gpu_type=gpu_type,
    )

    if not non_interactive:
        print_fn("\nPerfientOS Environment Setup Wizard")
        print_fn(f"Target file: {env_path}")
        print_fn("Press Enter on any prompt to keep the default/existing value shown in [brackets].\n")

        print_fn("[1/3] Local Network Access")
        values["PERFIENT_LOCAL_DOMAIN"] = _prompt_local_domain(
            values["PERFIENT_LOCAL_DOMAIN"],
            input_fn=input_fn,
            print_fn=print_fn,
            availability_fn=availability_fn,
        )

        print_fn("\n[2/3] AI Agent Runtime, Inference Engine & Cloud Fallback (Optional)")
        values["AGENT_RUNTIME"] = _prompt_value(
            label=f"AGENT_RUNTIME ({', '.join(SUPPORTED_AGENT_RUNTIMES)})",
            default=values["AGENT_RUNTIME"] or "perfient",
            input_fn=input_fn,
            print_fn=print_fn,
            validator=_validate_agent_runtime,
        )

        chosen_agent = values["AGENT_RUNTIME"]
        if chosen_agent == "gaia":
            gaia_default = values["GAIA_API_KEY"]
            if force_regenerate_secrets or gaia_default in PLACEHOLDER_VALUES["GAIA_API_KEY"]:
                gaia_default = AGENT_SECRET_GENERATORS["gaia"][1]()
            values["GAIA_API_KEY"] = _prompt_value(
                label="GAIA_API_KEY (bearer key required by AMD GAIA agent runtime)",
                default=gaia_default,
                input_fn=input_fn,
                print_fn=print_fn,
                secret=True,
                required=True,
                placeholder_set=PLACEHOLDER_VALUES["GAIA_API_KEY"],
            )
            values["HERMES_API_KEY"] = ""
        elif chosen_agent == "hermes":
            hermes_default = values["HERMES_API_KEY"]
            if force_regenerate_secrets or hermes_default in PLACEHOLDER_VALUES["HERMES_API_KEY"]:
                hermes_default = AGENT_SECRET_GENERATORS["hermes"][1]()
            values["HERMES_API_KEY"] = _prompt_value(
                label="HERMES_API_KEY (bearer key for Nous Research Hermes Agent API gateway)",
                default=hermes_default,
                input_fn=input_fn,
                print_fn=print_fn,
                secret=True,
                required=True,
                placeholder_set=PLACEHOLDER_VALUES["HERMES_API_KEY"],
            )
            values["GAIA_API_KEY"] = ""
        else:
            values["GAIA_API_KEY"] = ""
            values["HERMES_API_KEY"] = ""

        rec_engine, rec_reason = _recommended_inference_engine(gpu_type)
        print_fn(f"  Recommendation: {rec_reason}")
        values["INFERENCE_ENGINE"] = _prompt_value(
            label=f"INFERENCE_ENGINE ({', '.join(SUPPORTED_INFERENCE_ENGINES)}; recommended: {rec_engine})",
            default=values["INFERENCE_ENGINE"] or rec_engine,
            input_fn=input_fn,
            print_fn=print_fn,
            validator=_validate_inference_engine,
        )
        print_fn("  Packaged models (additional supported models can be downloaded later from App Hub):")
        if len(PACKAGED_CHAT_MODELS) > 1:
            values["CHAT_MODEL_NAME"] = _prompt_value(
                label=f"CHAT_MODEL_NAME (packaged: {', '.join(PACKAGED_CHAT_MODELS)}; more models available later in App Hub)",
                default=values["CHAT_MODEL_NAME"] or PACKAGED_CHAT_MODELS[0],
                input_fn=input_fn,
                print_fn=print_fn,
                required=True,
            )
        else:
            values["CHAT_MODEL_NAME"] = values["CHAT_MODEL_NAME"] or PACKAGED_CHAT_MODELS[0]
            print_fn(f"  CHAT_MODEL_NAME={values['CHAT_MODEL_NAME']} (default single packaged model)")

        if len(PACKAGED_EMBEDDING_MODELS) > 1:
            values["EMBEDDING_MODEL_NAME"] = _prompt_value(
                label=f"EMBEDDING_MODEL_NAME (packaged: {', '.join(PACKAGED_EMBEDDING_MODELS)}; more models available later in App Hub)",
                default=values["EMBEDDING_MODEL_NAME"] or PACKAGED_EMBEDDING_MODELS[0],
                input_fn=input_fn,
                print_fn=print_fn,
                required=True,
            )
        else:
            values["EMBEDDING_MODEL_NAME"] = values["EMBEDDING_MODEL_NAME"] or PACKAGED_EMBEDDING_MODELS[0]
            print_fn(f"  EMBEDDING_MODEL_NAME={values['EMBEDDING_MODEL_NAME']} (default single packaged model)")

        if len(PACKAGED_IMAGE_MODELS) > 1:
            values["IMAGE_MODEL"] = _prompt_value(
                label=f"IMAGE_MODEL (packaged: {', '.join(PACKAGED_IMAGE_MODELS)}; more models available later in App Hub)",
                default=values["IMAGE_MODEL"] or PACKAGED_IMAGE_MODELS[0],
                input_fn=input_fn,
                print_fn=print_fn,
                required=True,
            )
        else:
            values["IMAGE_MODEL"] = values["IMAGE_MODEL"] or PACKAGED_IMAGE_MODELS[0]
            print_fn(f"  IMAGE_MODEL={values['IMAGE_MODEL']} (default single packaged model)")

        print_fn("  Cloud models (optional): connect anytime in Settings -> Cloud models -> Connect to Perfient Cloud.")

        print_fn("\n[3/3] Remote Access & Tunnel — FRP (Optional)")
        configure_tunnel = _prompt_yes_no(
            "Configure optional remote access & FRP reverse-proxy tunnel (`--profile tunnel`)?",
            default=bool(values["FRP_SERVER_ADDR"] or values["PERFIENT_PUBLIC_BASE_URL"]),
            input_fn=input_fn,
            print_fn=print_fn,
        )
        if configure_tunnel:
            values["PERFIENT_PUBLIC_BASE_URL"] = _prompt_value(
                label="PERFIENT_PUBLIC_BASE_URL (public HTTPS portal URL, e.g. https://alpha.box.perfient.com)",
                default=values["PERFIENT_PUBLIC_BASE_URL"],
                input_fn=input_fn,
                print_fn=print_fn,
                validator=lambda v: _validate_url(v, allow_empty=True),
                allow_clear=True,
            )
            values["FRP_SERVER_ADDR"] = _prompt_value(
                label="FRP_SERVER_ADDR (FRP server hostname or IP)",
                default=values["FRP_SERVER_ADDR"],
                input_fn=input_fn,
                print_fn=print_fn,
                required=True,
                placeholder_set=PLACEHOLDER_VALUES["FRP_SERVER_ADDR"],
            )
            values["FRP_SERVER_PORT"] = _prompt_value(
                label="FRP_SERVER_PORT",
                default=values["FRP_SERVER_PORT"] or "7000",
                input_fn=input_fn,
                print_fn=print_fn,
                validator=_validate_port,
            )
            values["FRP_AUTH_TOKEN"] = _prompt_value(
                label="FRP_AUTH_TOKEN (shared FRPS auth token)",
                default=values["FRP_AUTH_TOKEN"],
                input_fn=input_fn,
                print_fn=print_fn,
                secret=True,
                required=True,
                placeholder_set=PLACEHOLDER_VALUES["FRP_AUTH_TOKEN"],
            )
            values["FRP_SUBDOMAIN"] = _prompt_value(
                label="FRP_SUBDOMAIN (optional HTTP gateway subdomain label for this box, e.g. alpha)",
                default=(
                    values["FRP_SUBDOMAIN"]
                    or _infer_subdomain_from_public_url(
                        values["PERFIENT_PUBLIC_BASE_URL"],
                        values["PERFIENT_CUSTOM_APP_DOMAIN"],
                    )
                ),
                input_fn=input_fn,
                print_fn=print_fn,
                validator=_validate_subdomain,
                allow_clear=True,
            )
            values["FRP_SSH_REMOTE_PORT"] = _prompt_value(
                label="FRP_SSH_REMOTE_PORT",
                default=values["FRP_SSH_REMOTE_PORT"] or "6000",
                input_fn=input_fn,
                print_fn=print_fn,
                validator=_validate_port,
            )
            values["PERFIENT_CUSTOM_APP_DOMAIN"] = _derive_custom_app_domain(
                values["PERFIENT_PUBLIC_BASE_URL"],
                values["FRP_SUBDOMAIN"],
                fallback=values["PERFIENT_CUSTOM_APP_DOMAIN"] or DEFAULT_VALUES["PERFIENT_CUSTOM_APP_DOMAIN"],
            )
        else:
            values["PERFIENT_PUBLIC_BASE_URL"] = ""
            values["FRP_SERVER_ADDR"] = ""
            values["FRP_AUTH_TOKEN"] = ""
            values["FRP_SUBDOMAIN"] = ""
            print_fn("  Skipped remote access. You can configure it later in Settings -> Device -> Device Access.")

    content = build_env_content(values, extra_custom=extra_custom)
    write_env_file(env_path, content)

    print_fn(f"\nSaved configuration to {env_path}")
    for key in ("SEARXNG_SECRET", "GAIA_API_KEY", "HERMES_API_KEY", "FRP_AUTH_TOKEN"):
        if values.get(key):
            note = " (auto-generated; view/update in App Hub -> Plugins -> SearXNG)" if key == "SEARXNG_SECRET" else ""
            print_fn(f"  {key}={mask_secret(values[key])}{note}")
    print_fn(f"  AGENT_RUNTIME={values['AGENT_RUNTIME']}")
    print_fn(f"  INFERENCE_ENGINE={values['INFERENCE_ENGINE']}")
    print_fn(f"  PERFIENT_LOCAL_DOMAIN={values['PERFIENT_LOCAL_DOMAIN']}")
    if values.get("PERFIENT_PUBLIC_BASE_URL"):
        print_fn(f"  PERFIENT_PUBLIC_BASE_URL={values['PERFIENT_PUBLIC_BASE_URL']}")
    if values.get("FRP_SERVER_ADDR"):
        print_fn(f"  FRP_SERVER={values['FRP_SERVER_ADDR']}:{values['FRP_SERVER_PORT']}")
    if extra_custom:
        print_fn(f"  Preserved {len(extra_custom)} custom user variable(s).")
    print_fn(f"\nNext step:\n  {compose_command_for(values, appliance=appliance, gpu_type=gpu_type)}")
    if appliance and gpu_type != "amd" and values.get("INFERENCE_ENGINE") == "lemonade":
        print_fn(
            "  (Optional AMD GPU passthrough on Linux ROCm/Vulkan: replace -f data/inference/lemonade/docker-compose.yml with -f data/inference/lemonade/docker-compose.amd-gpu.yml)"
        )
    return values


def _detect_cpu_cores() -> Optional[int]:
    """Return logical CPU core count, or None if unavailable."""
    return os.cpu_count()


def _detect_total_ram_gb() -> Optional[float]:
    """Return total physical system RAM in GiB across Windows, Linux, and macOS."""
    try:
        if os.name == "nt":
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return stat.ullTotalPhys / (1024 ** 3)
            return None

        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) / (1024 ** 2)

        if sys.platform == "darwin":
            ok, out = _run_probe(["sysctl", "-n", "hw.memsize"], timeout=5)
            if ok and out.strip().isdigit():
                return int(out.strip()) / (1024 ** 3)

        if hasattr(os, "sysconf"):
            page_size = os.sysconf("SC_PAGE_SIZE")
            phys_pages = os.sysconf("SC_PHYS_PAGES")
            if isinstance(page_size, int) and isinstance(phys_pages, int) and page_size > 0 and phys_pages > 0:
                return (page_size * phys_pages) / (1024 ** 3)
    except Exception:
        return None
    return None


def _detect_disk_free_gb(path: Path) -> Optional[float]:
    """Return free disk space in GiB at the closest existing parent of path."""
    try:
        candidate = path.resolve()
        while not candidate.exists() and candidate != candidate.parent:
            candidate = candidate.parent
        target = candidate if candidate.exists() else ROOT
        return shutil.disk_usage(target).free / (1024 ** 3)
    except Exception:
        return None


def _run_probe(cmd: list[str], *, timeout: int = 10) -> tuple[bool, str]:
    """Run a short diagnostic command and return (success, combined_output)."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        parts = [part.strip() for part in (proc.stdout, proc.stderr) if part and part.strip()]
        return proc.returncode == 0, "\n".join(parts)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def _detect_gpu_hint(
    *,
    command_runner: Callable[..., tuple[bool, str]] = _run_probe,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
) -> str:
    """Return a concise description of local GPU/accelerator capabilities."""
    if which_fn("nvidia-smi"):
        ok, out = command_runner(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            timeout=5,
        )
        first_line = out.splitlines()[0].strip() if ok and out.strip() else ""
        if first_line:
            return f"NVIDIA GPU ({first_line})"
    if sys.platform.startswith("linux"):
        has_kfd = Path("/dev/kfd").exists()
        has_dri = Path("/dev/dri").exists()
        if has_kfd and has_dri:
            return "AMD ROCm/Vulkan GPU (/dev/kfd, /dev/dri)"
        if has_dri:
            return "GPU render device (/dev/dri)"
    if sys.platform == "darwin" and platform.machine().lower() in {"arm64", "aarch64"}:
        return "Apple Silicon unified memory"
    return "None detected (CPU mode)"


def _docker_start_hint() -> str:
    if os.name == "nt" or sys.platform == "darwin":
        return "Please start Docker Desktop and retry."
    return "Please start the Docker service (e.g. 'sudo systemctl start docker') and verify your user can access Docker, then retry."


def run_preflight_checks(
    *,
    print_fn: Callable[..., None] = print,
    check_path: Path = ROOT,
    command_runner: Callable[..., tuple[bool, str]] = _run_probe,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
) -> dict[str, Any]:
    """Verify host system requirements and Docker availability before setup."""
    errors: list[str] = []
    warnings: list[str] = []

    print_fn("==================================================")
    print_fn("    PERFIENTOS SYSTEM REQUIREMENTS PRE-CHECK      ")
    print_fn("==================================================")
    print_fn("[*] Verifying minimum system requirements...")

    platform_label = f"{platform.system()} ({platform.machine() or 'unknown'})"
    py_ver_tuple = (sys.version_info.major, sys.version_info.minor)
    py_ver_str = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    print_fn(f"    Platform: {platform_label} | Python: {py_ver_str}")
    if py_ver_tuple < MIN_PYTHON_VERSION:
        warnings.append(
            f"Python {MIN_PYTHON_VERSION[0]}.{MIN_PYTHON_VERSION[1]}+ is recommended (detected {py_ver_str})."
        )

    cpu_cores = _detect_cpu_cores()
    if cpu_cores is not None:
        print_fn(f"    Detected CPU Cores: {cpu_cores}")
        if cpu_cores < MIN_RECOMMENDED_CPU_CORES:
            warnings.append(
                f"Detected {cpu_cores} CPU core(s); {MIN_RECOMMENDED_CPU_CORES}+ cores recommended for PerfientOS."
            )
    else:
        print_fn("    Detected CPU Cores: Unknown")

    ram_gb = _detect_total_ram_gb()
    if ram_gb is not None:
        note = ""
        if ram_gb < MIN_RECOMMENDED_RAM_GB:
            warnings.append(
                f"Detected {ram_gb:.1f} GB RAM; {MIN_RECOMMENDED_RAM_GB:.0f} GB minimum ({IDEAL_LLM_RAM_GB:.0f}+ GB recommended for local LLMs)."
            )
        elif ram_gb < IDEAL_LLM_RAM_GB:
            note = f" ({IDEAL_LLM_RAM_GB:.0f}+ GB recommended for local LLMs)"
        print_fn(f"    Detected System RAM: {ram_gb:.1f} GB{note}")
    else:
        print_fn("    Detected System RAM: Unknown")

    disk_free_gb = _detect_disk_free_gb(check_path)
    if disk_free_gb is not None:
        print_fn(f"    Available Disk Space: {disk_free_gb:.1f} GB")
        if disk_free_gb < MIN_RECOMMENDED_DISK_GB:
            warnings.append(
                f"Only {disk_free_gb:.1f} GB disk space free; {MIN_RECOMMENDED_DISK_GB:.0f}+ GB recommended for Docker images and local models."
            )
    else:
        print_fn("    Available Disk Space: Unknown")

    gpu_info = _detect_gpu_hint(command_runner=command_runner, which_fn=which_fn)
    gpu_type = _classify_gpu_type(gpu_info)
    print_fn(f"    Accelerator: {gpu_info}")

    docker_cli = bool(which_fn("docker"))
    docker_compose = False
    docker_daemon = False
    docker_requires_sudo = False

    if docker_cli:
        print_fn("    Docker CLI: Installed")
        compose_ok, compose_out = command_runner(["docker", "compose", "version"], timeout=10)
        if compose_ok:
            docker_compose = True
            compose_line = compose_out.splitlines()[0].strip() if compose_out else "v2"
            print_fn(f"    Docker Compose: Installed ({compose_line})")
        else:
            err = "Docker Compose v2 ('docker compose') is not available. Please install Docker Compose v2 before continuing."
            errors.append(err)
            print_fn(f"[-] Error: {err}")

        daemon_ok, daemon_out = command_runner(["docker", "info"], timeout=10)
        if daemon_ok:
            docker_daemon = True
            print_fn("    Docker Daemon: Active and responsive")
        else:
            permission_denied = "permission denied" in daemon_out.lower()
            if permission_denied:
                sudo_ok = False
                if which_fn("sudo"):
                    sudo_ok, _ = command_runner(["sudo", "-n", "docker", "info"], timeout=5)
                service_active = False
                if not sudo_ok and which_fn("systemctl"):
                    sys_ok, sys_out = command_runner(["systemctl", "is-active", "docker"], timeout=5)
                    service_active = sys_ok and sys_out.strip().lower() == "active"

                if sudo_ok or service_active:
                    docker_daemon = True
                    docker_requires_sudo = True
                    print_fn("    Docker Daemon: Active (requires sudo or 'docker' group access for current user)")
                    warnings.append(
                        "Current user cannot access /var/run/docker.sock directly (permission denied). "
                        "Run Docker commands with 'sudo', or add your user to the docker group "
                        "('sudo usermod -aG docker $USER' and re-login)."
                    )

            if not docker_daemon:
                detail = ""
                if daemon_out:
                    lines = [ln.strip() for ln in daemon_out.splitlines() if ln.strip()]
                    matched = next(
                        (
                            ln
                            for ln in lines
                            if any(tok in ln.lower() for tok in ("error", "permission denied", "cannot connect", "failed"))
                        ),
                        lines[-1] if lines else "",
                    )
                    if matched:
                        detail = f" Detail: {matched}"
                err = f"Docker daemon is not running or not accessible. {_docker_start_hint()}{detail}"
                errors.append(err)
                print_fn(f"[-] Error: {err}")
    else:
        err = "Docker is not installed. Please install Docker Engine or Docker Desktop before continuing."
        errors.append(err)
        print_fn(f"[-] Error: {err}")

    for warn in warnings:
        print_fn(f"[!] Warning: {warn}")

    if not errors:
        print_fn("[+] Pre-flight checks passed.\n")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "platform": platform_label,
        "python_version": py_ver_str,
        "cpu_cores": cpu_cores,
        "ram_gb": ram_gb,
        "disk_free_gb": disk_free_gb,
        "gpu": gpu_info,
        "gpu_type": gpu_type,
        "docker_cli": docker_cli,
        "docker_compose": docker_compose,
        "docker_daemon": docker_daemon,
        "docker_requires_sudo": docker_requires_sudo,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Configure mandatory and optional PerfientOS environment variables into .env."
    )
    parser.add_argument(
        "--defaults",
        "--non-interactive",
        dest="non_interactive",
        action="store_true",
        help="Run non-interactively using defaults and auto-generated secrets.",
    )
    parser.add_argument(
        "--env-file",
        default=str(ROOT / ".env"),
        help="Path to the .env file to create or update (default: <repo>/.env).",
    )
    parser.add_argument(
        "--force-regenerate-secrets",
        action="store_true",
        help="Regenerate SEARXNG_SECRET (and active agent secret) even if already set.",
    )
    parser.add_argument(
        "--appliance",
        action="store_true",
        help="Pre-select Linux Perfient Box hardware appliance defaults.",
    )
    parser.add_argument(
        "--skip-precheck",
        action="store_true",
        help="Skip system requirements and Docker pre-flight checks.",
    )
    parser.add_argument(
        "--precheck-only",
        action="store_true",
        help="Run system requirements pre-flight checks and exit without writing .env.",
    )
    args = parser.parse_args(argv)
    env_path = Path(args.env_file).expanduser().resolve()

    detected_gpu_type: Optional[str] = None
    if args.precheck_only or not args.skip_precheck:
        precheck = run_preflight_checks(check_path=env_path.parent)
        detected_gpu_type = precheck.get("gpu_type")
        if args.precheck_only:
            return 0 if precheck["ok"] else 1
        if not precheck["ok"]:
            print(
                "Pre-flight check failed. Fix the error(s) above and retry, "
                "or pass --skip-precheck to generate .env without Docker running."
            )
            return 1

    run_setup(
        env_path,
        non_interactive=args.non_interactive,
        force_regenerate_secrets=args.force_regenerate_secrets,
        appliance=args.appliance,
        gpu_type=detected_gpu_type,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
