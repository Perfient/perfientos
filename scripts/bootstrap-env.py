#!/usr/bin/env python3
"""Create and persist local PerfientOS secrets in .env (Windows/macOS/Linux)."""

from __future__ import annotations

import os
import secrets
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MANDATORY_GENERATED = {
    "SEARXNG_SECRET": lambda: secrets.token_urlsafe(48),
}
AGENT_GENERATED = {
    "gaia": ("GAIA_API_KEY", lambda: secrets.token_hex(32)),
    "hermes": ("HERMES_API_KEY", lambda: secrets.token_hex(32)),
}
PLACEHOLDER_VALUES = {
    "GAIA_API_KEY": {"", "replace-with-a-random-64-character-hex-key"},
    "HERMES_API_KEY": {"", "replace-with-a-random-hermes-key"},
    "SEARXNG_SECRET": {"", "replace-with-a-random-searxng-secret"},
}


def parse_env(lines: list[str]) -> tuple[list[str], dict[str, str]]:
    values: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return lines, values


def _safe_chmod(path: Path, mode: int) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def ensure_env(root: Path = ROOT) -> Path:
    env_file = root / ".env"
    example_file = root / ".env.example"

    if not env_file.exists():
        if example_file.exists():
            env_file.write_text(example_file.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            env_file.write_text("", encoding="utf-8")
        _safe_chmod(env_file, 0o600)

    lines, values = parse_env(env_file.read_text(encoding="utf-8").splitlines())
    target_keys: dict[str, object] = dict(MANDATORY_GENERATED)
    agent_runtime = values.get("AGENT_RUNTIME", "perfient").strip().lower()
    if agent_runtime in AGENT_GENERATED:
        agent_key, agent_gen = AGENT_GENERATED[agent_runtime]
        target_keys[agent_key] = agent_gen

    changed = False
    for key, generate in target_keys.items():
        current = values.get(key, "")
        if current in PLACEHOLDER_VALUES.get(key, {""}):
            values[key] = generate()
            changed = True

    if changed:
        replaced: set[str] = set()
        output: list[str] = []
        for line in lines:
            if "=" in line and not line.lstrip().startswith("#"):
                key = line.split("=", 1)[0].strip()
                if key in target_keys:
                    if key not in replaced:
                        output.append(f"{key}={values[key]}")
                        replaced.add(key)
                    continue
            output.append(line)
        for key in target_keys:
            if key not in replaced:
                output.append(f"{key}={values[key]}")

        fd, temp_name = tempfile.mkstemp(prefix=".env.", dir=root, text=True)
        try:
            if os.name != "nt" and hasattr(os, "fchmod"):
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as temp_file:
                temp_file.write("\n".join(output).rstrip() + "\n")
            os.replace(temp_name, env_file)
            _safe_chmod(env_file, 0o600)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    _safe_chmod(env_file, 0o600)
    return env_file


def main() -> None:
    env_file = ensure_env(ROOT)
    print(f"Local PerfientOS secrets are present and persisted in {env_file}.")


if __name__ == "__main__":
    main()
