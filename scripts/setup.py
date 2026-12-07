#!/usr/bin/env python3
"""Interactive and non-interactive environment setup wizard for PerfientOS (Windows/macOS/Linux)."""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]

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
    "PERFIENT_LOCAL_DOMAIN": "http://localhost",
    "PERFIENT_PUBLIC_BASE_URL": "",
    "PERFIENT_CUSTOM_APP_DOMAIN": "box.perfient.com",
    "AGENT_RUNTIME": "perfient",
    "GAIA_API_KEY": "",
    "HERMES_API_KEY": "",
    "INFERENCE_ENGINE": "llama-cpp",
    "CHAT_MODEL_NAME": PACKAGED_CHAT_MODELS[0],
    "EMBEDDING_MODEL_NAME": PACKAGED_EMBEDDING_MODELS[0],
    "IMAGE_MODEL": PACKAGED_IMAGE_MODELS[0],
    "OPENROUTER_API_KEY": "",
    "OPENROUTER_DEFAULT_MODEL": "anthropic/claude-3.5-sonnet",
    "FRP_SERVER_ADDR": "",
    "FRP_SERVER_PORT": "7000",
    "FRP_AUTH_TOKEN": "",
    "FRP_SUBDOMAIN": "",
    "FRP_SSH_REMOTE_PORT": "6000",
    "ENABLE_APPLIANCE_WATCHDOGS": "0",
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
    "OPENROUTER_API_KEY",
    "OPENROUTER_DEFAULT_MODEL",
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
    "OPENROUTER_API_KEY",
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
        f"PERFIENT_LOCAL_DOMAIN={values.get('PERFIENT_LOCAL_DOMAIN', 'http://localhost')}",
        f"PERFIENT_PUBLIC_BASE_URL={values.get('PERFIENT_PUBLIC_BASE_URL', '')}",
        f"PERFIENT_CUSTOM_APP_DOMAIN={values.get('PERFIENT_CUSTOM_APP_DOMAIN', 'box.perfient.com')}",
        "",
        "# === AI Agent Runtime (Optional — Apache/MIT open-source agents under data/agents/) ===",
        f"AGENT_RUNTIME={values.get('AGENT_RUNTIME', 'perfient')}",
        f"GAIA_API_KEY={values.get('GAIA_API_KEY', '')}",
        f"HERMES_API_KEY={values.get('HERMES_API_KEY', '')}",
        "",
        "# === AI Inference Engine, Packaged Models & Cloud Fallback (Optional) ===",
        f"INFERENCE_ENGINE={values.get('INFERENCE_ENGINE', 'llama-cpp')}",
        f"CHAT_MODEL_NAME={values.get('CHAT_MODEL_NAME', PACKAGED_CHAT_MODELS[0])}",
        f"EMBEDDING_MODEL_NAME={values.get('EMBEDDING_MODEL_NAME', PACKAGED_EMBEDDING_MODELS[0])}",
        f"IMAGE_MODEL={values.get('IMAGE_MODEL', PACKAGED_IMAGE_MODELS[0])}",
        f"OPENROUTER_API_KEY={values.get('OPENROUTER_API_KEY', '')}",
        f"OPENROUTER_DEFAULT_MODEL={values.get('OPENROUTER_DEFAULT_MODEL', 'anthropic/claude-3.5-sonnet')}",
        "",
        "# === Remote Tunnel & Cloud Backup - FRP (Optional, used with --profile tunnel) ===",
        f"FRP_SERVER_ADDR={values.get('FRP_SERVER_ADDR', '')}",
        f"FRP_SERVER_PORT={values.get('FRP_SERVER_PORT', '7000')}",
        f"FRP_AUTH_TOKEN={values.get('FRP_AUTH_TOKEN', '')}",
        f"FRP_SUBDOMAIN={values.get('FRP_SUBDOMAIN', '')}",
        f"FRP_SSH_REMOTE_PORT={values.get('FRP_SSH_REMOTE_PORT', '6000')}",
        "",
        "# === Deployment Mode (Optional) ===",
        f"ENABLE_APPLIANCE_WATCHDOGS={values.get('ENABLE_APPLIANCE_WATCHDOGS', '0')}",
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


def compose_command_for(values: dict[str, str]) -> str:
    """Build the recommended docker compose launch command for the chosen config."""
    engine = (values.get("INFERENCE_ENGINE") or "llama-cpp").strip().lower()
    agent = (values.get("AGENT_RUNTIME") or "perfient").strip().lower()
    if agent == "native":
        agent = "perfient"
    is_appliance = values.get("ENABLE_APPLIANCE_WATCHDOGS") == "1"

    overlays: list[str] = []

    def _add_overlay(flag: str) -> None:
        if flag not in overlays:
            overlays.append(flag)

    if is_appliance:
        _add_overlay("-f docker-compose.appliance.yml")
    if engine in SUPPORTED_INFERENCE_ENGINES:
        _add_overlay(f"-f data/inference/{engine}/docker-compose.yml")
    if agent in {"gaia", "hermes", "openhands"}:
        _add_overlay(f"-f data/agents/{agent}/docker-compose.yml")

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

    agent_runtime = (values.get("AGENT_RUNTIME") or "perfient").strip().lower()
    if agent_runtime == "native" or agent_runtime not in SUPPORTED_AGENT_RUNTIMES:
        agent_runtime = "perfient"
    values["AGENT_RUNTIME"] = agent_runtime

    inference_engine = (values.get("INFERENCE_ENGINE") or "llama-cpp").strip().lower()
    if inference_engine not in SUPPORTED_INFERENCE_ENGINES:
        inference_engine = "llama-cpp"
    values["INFERENCE_ENGINE"] = inference_engine

    if agent_runtime in AGENT_SECRET_GENERATORS:
        secret_key, generate = AGENT_SECRET_GENERATORS[agent_runtime]
        current_secret = values.get(secret_key, "").strip()
        if force_regenerate_secrets or current_secret in PLACEHOLDER_VALUES[secret_key]:
            values[secret_key] = generate()

    if appliance:
        values["ENABLE_APPLIANCE_WATCHDOGS"] = "1"
        if not existing.get("PERFIENT_LOCAL_DOMAIN"):
            values["PERFIENT_LOCAL_DOMAIN"] = "http://perfientbox.local"

    return values


def run_setup(
    env_path: Path,
    *,
    non_interactive: bool = False,
    force_regenerate_secrets: bool = False,
    appliance: bool = False,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[..., None] = print,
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
    )

    if not non_interactive:
        print_fn("\nPerfientOS Environment Setup Wizard")
        print_fn(f"Target file: {env_path}")
        print_fn("Press Enter on any prompt to keep the default/existing value shown in [brackets].\n")

        print_fn("[1/4] Core Access, Domains & Security (Optional)")
        values["PERFIENT_LOCAL_DOMAIN"] = _prompt_value(
            label="PERFIENT_LOCAL_DOMAIN (local access URL)",
            default=values["PERFIENT_LOCAL_DOMAIN"] or "http://localhost",
            input_fn=input_fn,
            print_fn=print_fn,
            validator=lambda v: _validate_url(v, allow_empty=False),
        )
        values["PERFIENT_PUBLIC_BASE_URL"] = _prompt_value(
            label="PERFIENT_PUBLIC_BASE_URL (optional public HTTPS URL, e.g. https://box.example.com)",
            default=values["PERFIENT_PUBLIC_BASE_URL"],
            input_fn=input_fn,
            print_fn=print_fn,
            validator=lambda v: _validate_url(v, allow_empty=True),
            allow_clear=True,
        )
        values["PERFIENT_CUSTOM_APP_DOMAIN"] = _prompt_value(
            label="PERFIENT_CUSTOM_APP_DOMAIN (base domain for custom app subdomains)",
            default=values["PERFIENT_CUSTOM_APP_DOMAIN"] or "box.perfient.com",
            input_fn=input_fn,
            print_fn=print_fn,
            validator=_validate_domain,
        )

        print_fn("\n[2/4] AI Agent Runtime, Inference Engine, Packaged Models & Cloud Fallback (Optional)")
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

        values["INFERENCE_ENGINE"] = _prompt_value(
            label=f"INFERENCE_ENGINE ({', '.join(SUPPORTED_INFERENCE_ENGINES)})",
            default=values["INFERENCE_ENGINE"] or "llama-cpp",
            input_fn=input_fn,
            print_fn=print_fn,
            validator=_validate_inference_engine,
        )
        print_fn("  Packaged models (additional supported models can be downloaded later from App Hub):")
        values["CHAT_MODEL_NAME"] = _prompt_value(
            label=f"CHAT_MODEL_NAME (packaged: {', '.join(PACKAGED_CHAT_MODELS)}; more models available later in App Hub)",
            default=values["CHAT_MODEL_NAME"] or PACKAGED_CHAT_MODELS[0],
            input_fn=input_fn,
            print_fn=print_fn,
            required=True,
        )
        values["EMBEDDING_MODEL_NAME"] = _prompt_value(
            label=f"EMBEDDING_MODEL_NAME (packaged: {', '.join(PACKAGED_EMBEDDING_MODELS)}; more models available later in App Hub)",
            default=values["EMBEDDING_MODEL_NAME"] or PACKAGED_EMBEDDING_MODELS[0],
            input_fn=input_fn,
            print_fn=print_fn,
            required=True,
        )
        values["IMAGE_MODEL"] = _prompt_value(
            label=f"IMAGE_MODEL (packaged: {', '.join(PACKAGED_IMAGE_MODELS)}; more models available later in App Hub)",
            default=values["IMAGE_MODEL"] or PACKAGED_IMAGE_MODELS[0],
            input_fn=input_fn,
            print_fn=print_fn,
            required=True,
        )
        configure_openrouter = _prompt_yes_no(
            "Configure OpenRouter cloud AI fallback?",
            default=bool(values["OPENROUTER_API_KEY"]),
            input_fn=input_fn,
            print_fn=print_fn,
        )
        if configure_openrouter:
            values["OPENROUTER_API_KEY"] = _prompt_value(
                label="OPENROUTER_API_KEY",
                default=values["OPENROUTER_API_KEY"],
                input_fn=input_fn,
                print_fn=print_fn,
                secret=True,
                allow_clear=True,
            )
            values["OPENROUTER_DEFAULT_MODEL"] = _prompt_value(
                label="OPENROUTER_DEFAULT_MODEL",
                default=values["OPENROUTER_DEFAULT_MODEL"] or "anthropic/claude-3.5-sonnet",
                input_fn=input_fn,
                print_fn=print_fn,
                required=True,
            )
        else:
            values["OPENROUTER_API_KEY"] = ""

        print_fn("\n[3/4] Remote Tunnel & Cloud Backup — FRP (Optional)")
        configure_tunnel = _prompt_yes_no(
            "Configure optional FRP reverse-proxy tunnel (`--profile tunnel`)?",
            default=bool(values["FRP_SERVER_ADDR"]),
            input_fn=input_fn,
            print_fn=print_fn,
        )
        if configure_tunnel:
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
                label="FRP_SUBDOMAIN (optional HTTP gateway subdomain, e.g. mybox)",
                default=values["FRP_SUBDOMAIN"],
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
        else:
            values["FRP_SERVER_ADDR"] = ""
            values["FRP_AUTH_TOKEN"] = ""
            values["FRP_SUBDOMAIN"] = ""

        print_fn("\n[4/4] Deployment Mode (Optional)")
        enable_appliance = _prompt_yes_no(
            "Enable Linux Perfient Box hardware appliance mode (ENABLE_APPLIANCE_WATCHDOGS)?",
            default=appliance or values["ENABLE_APPLIANCE_WATCHDOGS"] == "1",
            input_fn=input_fn,
            print_fn=print_fn,
        )
        values["ENABLE_APPLIANCE_WATCHDOGS"] = "1" if enable_appliance else "0"

    content = build_env_content(values, extra_custom=extra_custom)
    write_env_file(env_path, content)

    print_fn(f"\nSaved configuration to {env_path}")
    for key in ("SEARXNG_SECRET", "GAIA_API_KEY", "HERMES_API_KEY", "OPENROUTER_API_KEY", "FRP_AUTH_TOKEN"):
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
    print_fn(f"\nNext step:\n  {compose_command_for(values)}")
    if values.get("ENABLE_APPLIANCE_WATCHDOGS") == "1" and values.get("INFERENCE_ENGINE") == "lemonade":
        print_fn(
            "  (Optional AMD GPU passthrough on Linux ROCm/Vulkan: replace -f data/inference/lemonade/docker-compose.yml with -f data/inference/lemonade/docker-compose.amd-gpu.yml)"
        )
    return values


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
    args = parser.parse_args(argv)
    run_setup(
        Path(args.env_file).expanduser().resolve(),
        non_interactive=args.non_interactive,
        force_regenerate_secrets=args.force_regenerate_secrets,
        appliance=args.appliance,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
