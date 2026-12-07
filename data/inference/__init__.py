"""
User-installable local inference engines for PerfientOS (`data/inference/`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

__all__ = [
    "LlamaCppProvider",
    "LemonadeProvider",
    "OllamaProvider",
    "VLLMProvider",
    "discover_inference_engines",
]

_PROVIDER_EXPORTS = {
    "LlamaCppProvider": ("inference.llama_cpp", "LlamaCppProvider"),
    "LemonadeProvider": ("inference.lemonade", "LemonadeProvider"),
    "OllamaProvider": ("inference.ollama", "OllamaProvider"),
    "VLLMProvider": ("inference.vllm", "VLLMProvider"),
}


def __getattr__(name: str) -> Any:
    if name in _PROVIDER_EXPORTS:
        module_name, attr_name = _PROVIDER_EXPORTS[name]
        module = __import__(module_name, fromlist=[attr_name])
        return getattr(module, attr_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def discover_inference_engines(inference_dir: Path | None = None) -> list[dict[str, Any]]:
    """Scan `data/inference/*/engine.yaml` and return sorted engine manifests."""
    root = inference_dir or Path(__file__).resolve().parent
    engines: list[dict[str, Any]] = []
    if not root.is_dir():
        return engines
    for child in sorted(root.iterdir()):
        manifest_path = child / "engine.yaml"
        if not child.is_dir() or not manifest_path.is_file():
            continue
        try:
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        if isinstance(data, dict) and data.get("id"):
            engines.append(data)
    return engines
