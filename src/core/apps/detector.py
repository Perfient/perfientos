"""
Universal App Project Detector & Manifest Synthesizer for PerfientOS.
Automatically classifies external projects (Google AI Studio, Bolt, Lovable, Vite/React,
Static HTML, Node/Python web apps) and synthesizes least-privilege manifests without
requiring bespoke PerfientOS templates.
"""
from __future__ import annotations

import html
import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from core.apps.models import (
    AccessControlPolicy,
    AppArchetype,
    AppEntrypoints,
    AppManifest,
    AppPermissions,
    DetectedAppProfile,
    ModelPermissions,
    NetworkPermissions,
    StoragePermissions,
    TrustTier,
)

logger = logging.getLogger(__name__)

_GENERIC_PKG_NAMES = {
    "react-example",
    "vite-project",
    "vite-react",
    "vite-react-ts",
    "my-app",
    "app",
    "nextjs-app",
    "starter",
    "template",
}

_SOURCE_EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".py"}
_AI_IMPORT_PATTERNS = [
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]@google/genai['"]"""), "@google/genai"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]@google/generative-ai['"]"""), "@google/generative-ai"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]openai['"]"""), "openai"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]@anthropic-ai/sdk['"]"""), "@anthropic-ai/sdk"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]ai['"]"""), "vercel-ai-sdk"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]@ai-sdk/openai['"]"""), "@ai-sdk/openai"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]@ai-sdk/anthropic['"]"""), "@ai-sdk/anthropic"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]@ai-sdk/google['"]"""), "@ai-sdk/google"),
    (re.compile(r"""(?:from\s+|import\s*\(|require\s*\()\s*['"]ollama['"]"""), "ollama-js"),
    (re.compile(r"(?m)^\s*(?:import|from)\s+openai(?:\b|\.)"), "openai-python"),
    (re.compile(r"(?m)^\s*(?:import|from)\s+anthropic(?:\b|\.)"), "anthropic-python"),
    (re.compile(r"(?m)^\s*(?:import|from)\s+ollama(?:\b|\.)"), "ollama-python"),
    (re.compile(r"(?m)^\s*(?:import\s+google\.generativeai|from\s+google(?:\.generativeai)?\s+import\s+genai)"), "google-genai-python"),
    (re.compile(r"(?m)^\s*(?:import|from)\s+(?:langchain_openai|langchain_anthropic|langchain_ollama|litellm)(?:\b|\.)"), "langchain-litellm"),
]
_GO_AI_MOD_PATTERNS = (
    ("go-openai", "go-openai"),
    ("openai-go", "openai-go"),
    ("github.com/ollama/ollama", "ollama-go"),
    ("anthropic-sdk-go", "anthropic-go"),
    ("google.golang.org/genai", "google-genai-go"),
)
_DEFAULT_FONT_STYLE_HOSTS = ["https://fonts.googleapis.com", "https://fonts.gstatic.com"]
_WEB_SERVER_NODE_DEPS = {
    "express",
    "fastify",
    "koa",
    "hono",
    "next",
    "nuxt",
    "@sveltejs/kit",
    "astro",
    "@nestjs/core",
    "socket.io",
    "ws",
    "http-server",
    "serve",
    "vite",
    "webpack-dev-server",
    "remix",
    "@remix-run/node",
    "hapi",
    "@hapi/hapi",
    "polka",
    "restify",
    "elysia",
    "nitro",
    "strapi",
    "svelte",
    "solid-start",
    "@angular/ssr",
}
_WINDOWS_DOCKER_BASE_RE = re.compile(r"(?im)^\s*FROM\s+(?:--\S+\s+)*([^\s]+)")
_WINDOWS_DOCKER_IMAGE_HINTS = (
    "mcr.microsoft.com/windows/",
    "mcr.microsoft.com/dotnet/framework/",
    "nanoserver",
    "servercore",
    "windowsservercore",
)
_BROWSER_EXT_KEYS = {
    "background",
    "content_scripts",
    "browser_action",
    "page_action",
    "chrome_url_overrides",
    "devtools_page",
    "omnibox",
}


def _detect_native_nonweb_repo(source_dir: Path) -> tuple[str, str] | None:
    """Identify native compiled or mobile repositories lacking web/container entrypoints."""
    if (source_dir / "pubspec.yaml").is_file() and not (source_dir / "web" / "index.html").is_file():
        return ("flutter", "Native Flutter mobile/desktop project with no web build or Docker configuration.")
    if (source_dir / "Cargo.toml").is_file():
        return ("rust", "Native Rust binary/library project with no web UI or Linux Dockerfile.")
    if (source_dir / "go.mod").is_file():
        return ("go", "Native Go binary/library project with no web UI or Linux Dockerfile.")
    if (
        (source_dir / "Package.swift").is_file()
        or any(source_dir.glob("*.xcodeproj"))
        or any(source_dir.glob("*.xcworkspace"))
    ):
        return ("swift", "Native Apple/Swift project cannot run in PerfientOS's Linux web/container runtime.")
    if any(source_dir.glob("*.csproj")) or any(source_dir.glob("*.sln")):
        return ("dotnet", "Native .NET project with no Linux Dockerfile or web configuration.")
    if (source_dir / "CMakeLists.txt").is_file():
        return ("cpp", "Native C/C++ project with no web UI or Linux Dockerfile.")
    if (
        (source_dir / "AndroidManifest.xml").is_file()
        or (source_dir / "build.gradle").is_file()
        or (source_dir / "build.gradle.kts").is_file()
    ):
        return ("android-jvm", "Native Android/JVM project with no web UI or Linux Dockerfile.")
    return None


def _evaluate_perfient_compatibility(
    source_dir: Path,
    archetype: str,
    has_dockerfile: bool,
    dockerfile_path: Path | None,
    pkg_json: dict[str, Any],
    deps: dict[str, Any],
    scripts: dict[str, Any],
    has_index_html: bool,
    is_active_node_server: bool,
) -> list[str]:
    """Return concrete Perfient architecture incompatibility reasons for a detected project."""
    issues: list[str] = []

    if has_dockerfile:
        if dockerfile_path is not None and dockerfile_path.is_file():
            df_text = dockerfile_path.read_text(encoding="utf-8", errors="ignore")
            for match in _WINDOWS_DOCKER_BASE_RE.finditer(df_text):
                base_ref = match.group(1).strip().lower()
                if any(hint in base_ref for hint in _WINDOWS_DOCKER_IMAGE_HINTS):
                    issues.append("Uses a Windows-only Docker base image; PerfientOS runs Linux containers.")
                    break
        return issues

    if (
        (source_dir / "src-tauri" / "Cargo.toml").is_file()
        or (source_dir / "src-tauri" / "tauri.conf.json").is_file()
        or any(str(k).startswith("@tauri-apps/") for k in deps)
    ):
        issues.append(
            "Native desktop app (Tauri/Rust): requires the compiled src-tauri desktop shell for local "
            "OS/filesystem access and cannot run in PerfientOS's browser/container architecture."
        )

    if any(k in deps for k in ("electron", "electron-builder", "@electron-forge/cli")) and not is_active_node_server:
        issues.append(
            "Native desktop app (Electron): requires the Electron desktop runtime and OS IPC, which "
            "cannot run in PerfientOS's browser/container architecture."
        )

    if (source_dir / "wails.json").is_file() or "nw" in deps:
        issues.append(
            "Native desktop app (Wails/NW.js): requires a local desktop shell and cannot run in "
            "PerfientOS's browser/container architecture."
        )

    if not is_active_node_server:
        manifest_path = source_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(manifest_data, dict):
                    mv = manifest_data.get("manifest_version")
                    if mv in (2, 3) and any(k in manifest_data for k in _BROWSER_EXT_KEYS):
                        issues.append(
                            f"Browser extension (Manifest V{mv}): requires browser extension APIs "
                            "(chrome.*/browser.*) and cannot run as a PerfientOS web app."
                        )
            except Exception:
                pass

    engines = pkg_json.get("engines")
    if (isinstance(engines, dict) and "vscode" in engines) or (
        "@types/vscode" in deps and not has_index_html and not is_active_node_server
    ):
        issues.append(
            "VS Code / IDE extension: requires the VS Code extension host API and cannot run in PerfientOS."
        )

    if (
        "react-native" in deps
        and not any(k in deps for k in ("react-native-web", "next", "vite"))
        and not has_index_html
    ):
        issues.append("Native mobile app (React Native): has no web frontend or Linux server entrypoint.")

    if (
        pkg_json
        and archetype == AppArchetype.NODE_FULLSTACK.value
        and not is_active_node_server
        and not str(scripts.get("start") or "").strip()
        and not any(k in _WEB_SERVER_NODE_DEPS for k in deps)
        and not issues
    ):
        issues.append("Node.js CLI or library package with no web UI, HTTP server, or Dockerfile.")

    return issues


def slugify_app_id(raw: str) -> str:
    """Normalize any project name or filename into a valid APP_ID_REGEX slug."""
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    if len(cleaned) < 2:
        cleaned = f"{cleaned}app" if cleaned else "custom-app"
    if not cleaned[0].isalnum():
        cleaned = f"a{cleaned}"
    return cleaned[:64]


def parse_env_example(source_dir: Path) -> list[str]:
    """Extract declared environment variable names from .env.example / sample files."""
    found: list[str] = []
    seen: set[str] = set()
    for fname in (".env.example", ".env.sample", ".env.template", ".env.local.example"):
        fpath = source_dir / fname
        if not fpath.is_file():
            continue
        try:
            for line in fpath.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                key = stripped.split("=", 1)[0].strip()
                if key.startswith("export "):
                    key = key[7:].strip()
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) and key not in seen:
                    seen.add(key)
                    found.append(key)
        except Exception as exc:
            logger.debug("Could not parse %s: %s", fpath, exc)
    return found


def _parse_index_html(index_path: Path) -> tuple[str, str, list[str]]:
    """Extract title, meta description, and external font/style origins from index.html."""
    if not index_path.is_file():
        return "", "", []
    try:
        text = index_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return "", "", []

    title = ""
    title_match = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    if title_match:
        raw_title = html.unescape(re.sub(r"\s+", " ", title_match.group(1)).strip())
        # Prefer primary app title before em-dash / pipe subtitle if concise
        title = raw_title.split("—")[0].split("|")[0].strip() or raw_title

    desc = ""
    desc_match = re.search(
        r"""<meta[^>]+name=["']description["'][^>]+content=["'](.*?)["']""",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if not desc_match:
        desc_match = re.search(
            r"""<meta[^>]+content=["'](.*?)["'][^>]+name=["']description["']""",
            text,
            re.IGNORECASE | re.DOTALL,
        )
    if desc_match:
        desc = html.unescape(re.sub(r"\s+", " ", desc_match.group(1)).strip())

    hosts: list[str] = []
    for href in re.findall(r"""href=["'](https://[^"']+)["']""", text, re.IGNORECASE):
        parsed = urlparse(href)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            origin = f"{parsed.scheme}://{parsed.netloc}"
            if any(k in origin for k in ("fonts.", "cdn.", "unpkg", "jsdelivr")) and origin not in hosts:
                hosts.append(origin)
    return title, desc, hosts


def _detect_ai_sdk_imports(source_dir: Path) -> list[str]:
    """Scan actual app source code for active AI SDK imports (ignoring unused package.json templates)."""
    detected: list[str] = []
    seen: set[str] = set()
    search_roots = [source_dir / "src", source_dir]
    visited_files: set[Path] = set()

    for root_dir in search_roots:
        if not root_dir.is_dir():
            continue
        for fpath in root_dir.rglob("*"):
            if fpath in visited_files or not fpath.is_file():
                continue
            if any(part in {"node_modules", ".git", "dist", "build", "__pycache__"} for part in fpath.parts):
                continue
            if fpath.suffix.lower() not in _SOURCE_EXTENSIONS:
                continue
            visited_files.add(fpath)
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for pat, label in _AI_IMPORT_PATTERNS:
                if pat.search(content) and label not in seen:
                    seen.add(label)
                    detected.append(label)

    for go_mod in (source_dir / "go.mod", source_dir / "backend" / "go.mod"):
        if not go_mod.is_file():
            continue
        try:
            gm_text = go_mod.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for token, label in _GO_AI_MOD_PATTERNS:
            if token in gm_text and label not in seen:
                seen.add(label)
                detected.append(label)
    return detected


def _parse_pyproject_toml(pyproject_path: Path) -> tuple[str, str, str]:
    """Read basic [project] name, version, description without requiring extra dependencies."""
    if not pyproject_path.is_file():
        return "", "", ""
    try:
        text = pyproject_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return "", "", ""
    name = ""
    version = ""
    desc = ""
    in_project = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("["):
            in_project = line.lower() == "[project]"
            continue
        if not in_project or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().lower()
        val = val.strip().strip('"').strip("'")
        if key == "name" and not name:
            name = val
        elif key == "version" and not version:
            version = val
        elif key == "description" and not desc:
            desc = val
    return name, version, desc


def detect_project(source_dir: Path, fallback_name: str = "") -> DetectedAppProfile:
    """Inspect a project directory and infer its archetype, trust tier, and security defaults."""
    if not source_dir.is_dir():
        raise ValueError(f"Source directory '{source_dir}' does not exist.")

    manifest_file = source_dir / "perfient.yaml"
    if manifest_file.is_file():
        mdata = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}
        if not isinstance(mdata, dict):
            raise ValueError("Invalid 'perfient.yaml' format.")
        app_id = str(mdata.get("id") or slugify_app_id(fallback_name or source_dir.name))
        perms_file = source_dir / "permissions.yaml"
        perm_data = yaml.safe_load(perms_file.read_text(encoding="utf-8")) if perms_file.is_file() else {}
        perms = AppPermissions.model_validate(perm_data or {})
        return DetectedAppProfile(
            id=app_id,
            name=str(mdata.get("name") or app_id.title()),
            version=str(mdata.get("version") or "1.0.0"),
            description=str(mdata.get("description") or ""),
            archetype=str(mdata.get("archetype") or AppArchetype.NATIVE_PERFIENT.value),
            trust_tier=str(mdata.get("trust_tier") or TrustTier.NATIVE_VERIFIED.value),
            source_framework=str(mdata.get("source_framework") or "perfient-native"),
            has_perfient_yaml=True,
            needs_build=False,
            inferred_permissions=perms,
        )

    # Read metadata signals across ecosystems
    meta_json: dict[str, Any] = {}
    meta_path = source_dir / "metadata.json"
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                meta_json = loaded
        except Exception:
            pass

    pkg_json: dict[str, Any] = {}
    pkg_path = source_dir / "package.json"
    if pkg_path.is_file():
        try:
            loaded = json.loads(pkg_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(loaded, dict):
                pkg_json = loaded
        except Exception:
            pass

    html_title, html_desc, html_font_hosts = _parse_index_html(source_dir / "index.html")
    py_name, py_version, py_desc = _parse_pyproject_toml(source_dir / "pyproject.toml")

    readme_title = ""
    readme_path = source_dir / "README.md"
    if readme_path.is_file():
        for line in readme_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                cand = stripped[2:].strip()
                if cand and "run and deploy your ai studio app" not in cand.lower():
                    readme_title = cand
                break

    pkg_name = str(pkg_json.get("name") or "").strip()
    pkg_name_for_display = "" if pkg_name.lower() in _GENERIC_PKG_NAMES else pkg_name

    name = (
        str(meta_json.get("name") or "").strip()
        or pkg_name_for_display
        or html_title
        or py_name
        or readme_title
        or fallback_name.strip()
        or source_dir.name
        or "Custom App"
    )
    app_id = slugify_app_id(name)

    raw_version = str(pkg_json.get("version") or py_version or "1.0.0").strip()
    version = "1.0.0" if raw_version in {"", "0.0.0"} else raw_version
    description = (
        str(meta_json.get("description") or "").strip()
        or str(pkg_json.get("description") or "").strip()
        or html_desc
        or py_desc
        or ""
    )

    source_framework = ""
    if "majorCapabilities" in meta_json or "requestFramePermissions" in meta_json or (
        readme_path.is_file() and "ai.studio" in readme_path.read_text(encoding="utf-8", errors="ignore").lower()
    ):
        source_framework = "google-ai-studio"

    notes: list[str] = []
    deps = {
        **(pkg_json.get("dependencies") or {}),
        **(pkg_json.get("devDependencies") or {}),
    }
    scripts = pkg_json.get("scripts") or {}

    from core.apps.container_runner import find_compose_file, find_dockerfile

    dockerfile_path = find_dockerfile(source_dir)
    compose_path = find_compose_file(source_dir)
    has_dockerfile = (dockerfile_path is not None) or (compose_path is not None)
    has_index_html = (source_dir / "index.html").is_file()
    has_prebuilt_dist = (source_dir / "dist" / "index.html").is_file()
    has_prebuilt_build = (source_dir / "build" / "index.html").is_file()

    start_script = str(scripts.get("start") or "").lower()
    has_node_server_entry = any(
        (source_dir / f).is_file() for f in ("server.js", "server.ts", "app.js", "app.ts", "next.config.js", "next.config.mjs", "next.config.ts")
    )
    is_active_node_server = (
        has_node_server_entry
        or "next" in deps
        or any(tok in start_script for tok in ("node ", "tsx ", "ts-node ", "nodemon ", "next start"))
    )

    build_tool = ""
    frontend_output_dir = "."
    needs_build = False

    compatibility_issues: list[str] = []
    if has_dockerfile:
        archetype = AppArchetype.DOCKER_APP.value
        trust_tier = TrustTier.ISOLATED_CONTAINER.value
        if not source_framework:
            source_framework = "docker"
        notes.append("Docker configuration detected; requires isolated container execution.")
    elif pkg_json:
        if has_index_html and ("vite" in deps or "build" in scripts or "react-scripts" in deps) and not is_active_node_server:
            archetype = AppArchetype.VITE_SPA.value
            trust_tier = TrustTier.STATIC_SANDBOX.value
            if "vite" in deps or "vite" in str(scripts.get("build") or "").lower():
                build_tool = "vite"
                frontend_output_dir = "dist"
                needs_build = not has_prebuilt_dist
            elif "react-scripts" in deps:
                build_tool = "cra"
                frontend_output_dir = "build"
                needs_build = not has_prebuilt_build
            else:
                build_tool = "npm-build"
                frontend_output_dir = "build" if has_prebuilt_build and not has_prebuilt_dist else "dist"
                needs_build = not (has_prebuilt_dist or has_prebuilt_build)
            if not source_framework:
                source_framework = "vite-react" if build_tool == "vite" else "node-spa"
            if needs_build:
                notes.append("Frontend SPA source detected; will build inside ephemeral sandboxed container.")
            else:
                notes.append(f"Pre-built static bundle detected in '{frontend_output_dir}/'.")
        else:
            archetype = AppArchetype.NODE_FULLSTACK.value
            trust_tier = TrustTier.ISOLATED_CONTAINER.value
            if not source_framework:
                source_framework = "nodejs"
            notes.append("Node.js server application detected; requires isolated container runtime.")
    elif any((source_dir / f).is_file() for f in ("requirements.txt", "pyproject.toml", "app.py", "main.py", "manage.py")):
        archetype = AppArchetype.PYTHON_WEB.value
        trust_tier = TrustTier.ISOLATED_CONTAINER.value
        if not source_framework:
            source_framework = "python"
        notes.append("Python web application detected; requires isolated container runtime.")
    elif has_index_html or has_prebuilt_dist or has_prebuilt_build:
        archetype = AppArchetype.STATIC_HTML.value
        trust_tier = TrustTier.STATIC_SANDBOX.value
        if has_prebuilt_dist and not has_index_html:
            frontend_output_dir = "dist"
        elif has_prebuilt_build and not has_index_html:
            frontend_output_dir = "build"
        else:
            frontend_output_dir = "."
        if not source_framework:
            source_framework = "static-html"
        notes.append("Pure static web application detected; runs with zero server-side execution.")
    else:
        native_nonweb = _detect_native_nonweb_repo(source_dir)
        if native_nonweb is not None:
            source_framework, issue_msg = native_nonweb
            archetype = "incompatible"
            trust_tier = "incompatible"
            compatibility_issues = [issue_msg]
        else:
            raise ValueError(
                "Unrecognized app package: no 'perfient.yaml', 'package.json', 'index.html', "
                "'Dockerfile', or Python entrypoint found."
            )

    if archetype != "incompatible":
        compatibility_issues = _evaluate_perfient_compatibility(
            source_dir=source_dir,
            archetype=archetype,
            has_dockerfile=has_dockerfile,
            dockerfile_path=dockerfile_path,
            pkg_json=pkg_json,
            deps=deps,
            scripts=scripts,
            has_index_html=has_index_html,
            is_active_node_server=is_active_node_server,
        )

    is_compatible = len(compatibility_issues) == 0
    compatibility_status = "compatible" if is_compatible else "incompatible"
    incompatibility_reason = "" if is_compatible else "This app is not compatible with Perfient architecture."
    for issue in compatibility_issues:
        notes.append(f"Incompatible with Perfient architecture: {issue}")

    env_vars = parse_env_example(source_dir)
    ai_imports = _detect_ai_sdk_imports(source_dir)
    ai_bridge_mode = "local_only" if ai_imports else "none"
    if not ai_imports and any("GEMINI" in k or "OPENAI" in k or "ANTHROPIC" in k for k in env_vars):
        notes.append(".env.example mentions AI key placeholders, but source code makes no direct AI SDK calls.")

    font_hosts = list(_DEFAULT_FONT_STYLE_HOSTS)
    for host in html_font_hosts:
        if host not in font_hosts:
            font_hosts.append(host)

    inferred_perms = AppPermissions(
        storage=StoragePermissions(read=[], write=[f"/app-data/{app_id}"]),
        models=ModelPermissions(chat=[], embeddings=[]),
        network=NetworkPermissions(outbound=False, allowed_hosts=[]),
        tools=[],
        human_approval_required=[],
        access=AccessControlPolicy(
            require_auth=True,
            access_mode="all_users",
            allowed_users=[],
            allowed_agents=[],
            csp_connect_src=[],
            csp_font_style_hosts=font_hosts,
        ),
        env_vars_detected=env_vars,
        ai_bridge_mode=ai_bridge_mode,
    )

    return DetectedAppProfile(
        id=app_id,
        name=name,
        version=version,
        description=description,
        archetype=archetype,
        trust_tier=trust_tier,
        source_framework=source_framework,
        has_perfient_yaml=False,
        needs_build=needs_build,
        frontend_output_dir=frontend_output_dir,
        build_tool=build_tool,
        detected_env_vars=env_vars,
        ai_sdk_imports=ai_imports,
        inferred_permissions=inferred_perms,
        notes=notes,
        compatible=is_compatible,
        compatibility_status=compatibility_status,
        incompatibility_reason=incompatibility_reason,
        compatibility_issues=compatibility_issues,
    )


def apply_policy_overrides(permissions: AppPermissions, policy_overrides: dict[str, Any] | None) -> AppPermissions:
    """Merge user-supplied access, network, and AI bridge policy overrides onto AppPermissions."""
    if not policy_overrides:
        return permissions
    data = permissions.model_dump()
    access = data.setdefault("access", {})
    network = data.setdefault("network", {})
    storage = data.setdefault("storage", {})

    if "storage_read" in policy_overrides and policy_overrides["storage_read"] is not None:
        raw_sr = policy_overrides["storage_read"]
        if isinstance(raw_sr, str):
            raw_sr = [s.strip() for s in raw_sr.split(",") if s.strip()]
        storage["read"] = [str(s).strip() for s in raw_sr if str(s).strip()]
    if "storage_write" in policy_overrides and policy_overrides["storage_write"] is not None:
        raw_sw = policy_overrides["storage_write"]
        if isinstance(raw_sw, str):
            raw_sw = [s.strip() for s in raw_sw.split(",") if s.strip()]
        storage["write"] = [str(s).strip() for s in raw_sw if str(s).strip()]

    if "require_auth" in policy_overrides and policy_overrides["require_auth"] is not None:
        access["require_auth"] = bool(policy_overrides["require_auth"])
    if policy_overrides.get("access_mode") in {"all_users", "admin_only", "selected_users"}:
        access["access_mode"] = policy_overrides["access_mode"]
    if "allowed_users" in policy_overrides and policy_overrides["allowed_users"] is not None:
        raw_users = policy_overrides["allowed_users"]
        if isinstance(raw_users, str):
            raw_users = [u.strip() for u in raw_users.split(",") if u.strip()]
        access["allowed_users"] = [str(u).strip() for u in raw_users if str(u).strip()]
    if "allowed_agents" in policy_overrides and policy_overrides["allowed_agents"] is not None:
        raw_agents = policy_overrides["allowed_agents"]
        if isinstance(raw_agents, str):
            raw_agents = [a.strip() for a in raw_agents.split(",") if a.strip()]
        access["allowed_agents"] = [str(a).strip() for a in raw_agents if str(a).strip()]
    if "csp_connect_src" in policy_overrides and policy_overrides["csp_connect_src"] is not None:
        raw_csp = policy_overrides["csp_connect_src"]
        if isinstance(raw_csp, str):
            raw_csp = [h.strip() for h in raw_csp.split(",") if h.strip()]
        access["csp_connect_src"] = [str(h).strip() for h in raw_csp if str(h).strip()]
    if "allow_outbound" in policy_overrides and policy_overrides["allow_outbound"] is not None:
        network["outbound"] = bool(policy_overrides["allow_outbound"])
    if "outbound" in policy_overrides and policy_overrides["outbound"] is not None:
        network["outbound"] = bool(policy_overrides["outbound"])
    if "allowed_hosts" in policy_overrides and policy_overrides["allowed_hosts"] is not None:
        raw_hosts = policy_overrides["allowed_hosts"]
        if isinstance(raw_hosts, str):
            raw_hosts = [h.strip() for h in raw_hosts.split(",") if h.strip()]
        network["allowed_hosts"] = [str(h).strip() for h in raw_hosts if str(h).strip()]
    if policy_overrides.get("ai_bridge_mode") in {"none", "local_only", "cloud_sanitized"}:
        data["ai_bridge_mode"] = policy_overrides["ai_bridge_mode"]

    return AppPermissions.model_validate(data)


def synthesize_manifests(
    source_dir: Path,
    profile: DetectedAppProfile,
    override_metadata: dict[str, Any] | None = None,
    policy_overrides: dict[str, Any] | None = None,
) -> tuple[AppManifest, AppPermissions]:
    """Generate and persist perfient.yaml and permissions.yaml for an auto-detected project."""
    name = profile.name
    version = profile.version
    description = profile.description
    release_notes = ""

    if override_metadata:
        if override_metadata.get("name") and str(override_metadata["name"]).strip():
            name = str(override_metadata["name"]).strip()
        if override_metadata.get("version") and str(override_metadata["version"]).strip():
            version = str(override_metadata["version"]).strip()
        if override_metadata.get("description") and str(override_metadata["description"]).strip():
            description = str(override_metadata["description"]).strip()
        if override_metadata.get("release_notes") and str(override_metadata["release_notes"]).strip():
            release_notes = str(override_metadata["release_notes"]).strip()

    app_id = profile.id
    if override_metadata and override_metadata.get("name") and str(override_metadata["name"]).strip() and not profile.has_perfient_yaml:
        # Preserve detected ID unless detected ID was generic
        if app_id in {"custom-app", "react-example", "vite-project"}:
            app_id = slugify_app_id(str(override_metadata["name"]))

    out_dir = (profile.frontend_output_dir or ".").strip("/")
    frontend_entry: str | None = None
    if profile.trust_tier == TrustTier.STATIC_SANDBOX.value:
        frontend_entry = "index.html" if out_dir in {"", "."} else f"{out_dir}/index.html"

    runtime = (
        "static:dist"
        if profile.archetype == AppArchetype.VITE_SPA.value
        else "static:html"
        if profile.archetype == AppArchetype.STATIC_HTML.value
        else "node:22"
        if profile.archetype == AppArchetype.NODE_FULLSTACK.value
        else "docker:compose"
        if profile.archetype == AppArchetype.DOCKER_APP.value
        else "python:3.12"
    )

    manifest = AppManifest(
        id=app_id,
        name=name,
        version=version,
        description=description,
        release_notes=release_notes,
        author=profile.source_framework or "External",
        category="App",
        runtime=runtime,
        entrypoints=AppEntrypoints(frontend=frontend_entry),
        icon="box",
        tags=[t for t in [profile.archetype, profile.source_framework] if t],
        archetype=profile.archetype,
        trust_tier=profile.trust_tier,
        auto_adapted=True,
        source_framework=profile.source_framework,
    )

    perms = apply_policy_overrides(profile.inferred_permissions, policy_overrides)
    (source_dir / "perfient.yaml").write_text(
        yaml.safe_dump(manifest.model_dump(exclude_none=True), sort_keys=False),
        encoding="utf-8",
    )
    (source_dir / "permissions.yaml").write_text(
        yaml.safe_dump(perms.model_dump(exclude_none=True), sort_keys=False),
        encoding="utf-8",
    )
    return manifest, perms
