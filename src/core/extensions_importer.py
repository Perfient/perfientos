"""
Open-Standards Extension Importers for PerfientOS (Phase 4):
- Skills via universal SKILL.md (frontmatter + Markdown, .zip, or GitHub URL)
- Plugins via MCP Server URL, mcp.json, or OpenAPI JSON/YAML
- Agents via AGENT.md or external OpenAI-compatible HTTP endpoint + Zero-Trust RBAC
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml

from core.apps.github_import import download_github_repo_zip, safe_extract_zip
from core.apps.scanner import FORBIDDEN_PATH_SUBSTRINGS, SECRET_PATTERNS
from core.apps.secrets_store import set_app_secrets

logger = logging.getLogger(__name__)


def _slugify_ext_id(raw: str, fallback: str = "custom-ext") -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"x-{cleaned}" if cleaned else fallback
    return cleaned[:64]


def _scan_raw_text_for_hazards(text: str, filename: str = "input") -> None:
    """Reject obvious hardcoded secrets or host-escape paths before persisting imported extensions."""
    for lineno, line in enumerate((text or "").splitlines(), start=1):
        for forbidden in FORBIDDEN_PATH_SUBSTRINGS:
            if forbidden in line:
                raise PermissionError(f"Security scanner rejected '{filename}' line {lineno}: forbidden path '{forbidden}'.")
        for pat, desc in SECRET_PATTERNS:
            if pat.search(line):
                raise PermissionError(f"Security scanner rejected '{filename}' line {lineno}: {desc}.")


def _parse_markdown_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    text = (raw_text or "").lstrip("\ufeff")
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            fm = yaml.safe_load(parts[1]) or {}
            if isinstance(fm, dict):
                return fm, parts[2].strip()
    return {}, text.strip()


def _audit_extension_event(category_name: str, action: str, target_id: str, details: dict[str, Any]) -> None:
    try:
        from core.watchdog.schemas import EventCategory
        from core.watchdog.service import watchdog_service

        cat = getattr(EventCategory, category_name, EventCategory.APP_LIFECYCLE)
        watchdog_service.audit.log(
            category=cat,
            action_attempted=action,
            app_id=target_id,
            details=details,
        )
    except Exception:
        pass


def import_standard_skill(
    *,
    raw_text: str = "",
    zip_bytes: bytes | None = None,
    repo_url: str = "",
    agent_id: str = "general",
    filename: str = "SKILL.md",
) -> dict[str, Any]:
    """Import a universal SKILL.md (single markdown, .zip package, or GitHub URL) into PerfientOS."""
    import server
    from routers.extensions import _clear_deleted_extension_flag

    extras_dir_source: Path | None = None
    tmp_ctx: tempfile.TemporaryDirectory[str] | None = None
    try:
        if repo_url and repo_url.strip():
            tmp_ctx = tempfile.TemporaryDirectory(prefix="perfient_skill_gh_")
            zip_path, repo_name = download_github_repo_zip(repo_url.strip(), Path(tmp_ctx.name) / "skill.zip")
            zip_bytes = zip_path.read_bytes()
            if not filename or filename == "SKILL.md":
                filename = f"{repo_name}.md"

        if zip_bytes is not None:
            if tmp_ctx is None:
                tmp_ctx = tempfile.TemporaryDirectory(prefix="perfient_skill_zip_")
            tmp_root = Path(tmp_ctx.name)
            zpath = tmp_root / "pkg.zip"
            zpath.write_bytes(zip_bytes)
            extracted = tmp_root / "extracted"
            safe_extract_zip(zpath, extracted)

            skill_candidates = sorted(
                [p for p in extracted.rglob("*.md") if p.name.lower() == "skill.md"],
                key=lambda p: len(p.parts),
            )
            if not skill_candidates:
                skill_candidates = sorted(list(extracted.rglob("*.md")), key=lambda p: len(p.parts))
            if not skill_candidates:
                raise ValueError("No SKILL.md or markdown instruction file found in archive.")
            raw_text = skill_candidates[0].read_text(encoding="utf-8", errors="replace")
            extras_dir_source = skill_candidates[0].parent
            if not filename or filename == "SKILL.md":
                filename = skill_candidates[0].parent.name or skill_candidates[0].stem

        if not (raw_text or "").strip():
            raise ValueError("Provide SKILL.md content, a .md/.zip file, or a GitHub URL.")

        _scan_raw_text_for_hazards(raw_text, filename=filename)
        fm, body = _parse_markdown_frontmatter(raw_text)
        if not body and not fm:
            raise ValueError("SKILL.md content is empty.")

        heading_match = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        inferred_name = (
            str(fm.get("title") or fm.get("name") or "").strip()
            or (heading_match.group(1).strip() if heading_match else "")
            or Path(filename).stem.replace("_", " ").replace("-", " ").title()
        )
        skill_id = _slugify_ext_id(str(fm.get("id") or fm.get("name") or inferred_name), fallback="custom-skill")
        desc = str(fm.get("description") or "").strip()
        if not desc and body:
            first_para = next((ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("#")), "")
            desc = first_para[:240]

        target_agent = str(fm.get("agent_id") or agent_id or "general").strip() or "general"
        allowed_tools = [
            t for t in (fm.get("tools") or [])
            if isinstance(t, str) and t in getattr(server, "ALLOWED_AGENT_TOOLS", set())
        ]
        triggers = [str(t).strip() for t in (fm.get("triggers") or []) if str(t).strip()]
        if not triggers:
            triggers = [w for w in re.findall(r"[a-z0-9]{3,}", skill_id)][:5]

        normalized_fm = {
            "name": skill_id,
            "title": inferred_name,
            "description": desc or f"Skill imported from {filename}",
            "agent_id": target_agent,
            "tools": allowed_tools,
            "triggers": triggers,
            "enabled": True,
        }
        fm_yaml = yaml.safe_dump(normalized_fm, allow_unicode=True, sort_keys=False).strip()
        skills_dir = Path(server.SKILLS_DIR)
        skills_dir.mkdir(parents=True, exist_ok=True)
        skill_file = skills_dir / f"{skill_id}.md"
        skill_file.write_text(f"---\n{fm_yaml}\n---\n{body}\n", encoding="utf-8")

        # Preserve optional bundled scripts/references from SKILL.md folder
        if extras_dir_source and extras_dir_source.is_dir():
            for sub in ("scripts", "references", "resources", "examples"):
                src_sub = extras_dir_source / sub
                if src_sub.is_dir():
                    dest_sub = skills_dir / skill_id / sub
                    if dest_sub.exists():
                        shutil.rmtree(dest_sub, ignore_errors=True)
                    shutil.copytree(src_sub, dest_sub)

        agent_manifest_path = Path(server.AGENTS_DIR) / target_agent / "agent.yaml"
        if agent_manifest_path.is_file():
            agent_manifest = server._yaml_manifest(agent_manifest_path)
            skills_list = agent_manifest.setdefault("skills", [])
            if skill_id not in skills_list:
                skills_list.append(skill_id)
            server._replace_manifest(agent_manifest_path, agent_manifest)

        _clear_deleted_extension_flag("skill", skill_id, agent_id=target_agent)
        server.AGENTS = server.load_agents()
        _audit_extension_event("APP_LIFECYCLE", f"Imported standard SKILL.md '{skill_id}'", skill_id, {"agent_id": target_agent})
        return {"ok": True, "kind": "skill", "id": skill_id, "name": inferred_name, "agent_id": target_agent}
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def _build_mcp_plugin_manifest(
    *,
    plugin_id: str,
    name: str,
    description: str,
    mcp_config: dict[str, Any],
    agent_ids: list[str],
    auth_method: str = "none",
    allow_outbound: bool = True,
) -> dict[str, Any]:
    allowed_hosts: list[str] = []
    url_val = str(mcp_config.get("url") or "").strip()
    if url_val:
        parsed = urlparse(url_val)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid MCP server URL: '{url_val}'")
        if parsed.hostname:
            allowed_hosts.append(parsed.hostname)

    return {
        "id": plugin_id,
        "name": name,
        "description": description or f"MCP Server integration ({url_val or mcp_config.get('command', 'stdio')})",
        "protocol": "mcp",
        "mcp": mcp_config,
        "auth_method": auth_method,
        "auth_settings": {},
        "credentials": [],
        "capabilities": [
            {
                "action": "mcp_health",
                "description": f"Query MCP server tools for {name}",
                "endpoint": url_val.rstrip("/") if url_val else "http://127.0.0.1",
                "query_parameter": "q",
            }
        ],
        "agent_ids": agent_ids or ["general"],
        "allowed_hosts": allowed_hosts,
        "outbound_network": bool(allow_outbound),
        "enabled": True,
    }


def _parse_openapi_to_manifest(
    spec_data: dict[str, Any],
    *,
    plugin_id: str,
    name: str,
    agent_ids: list[str],
    allow_outbound: bool,
) -> dict[str, Any]:
    info = spec_data.get("info") if isinstance(spec_data.get("info"), dict) else {}
    resolved_name = name or str(info.get("title") or "OpenAPI Connector").strip()
    pid = plugin_id or _slugify_ext_id(resolved_name, fallback="openapi-plugin")
    desc = str(info.get("description") or f"Imported from OpenAPI specification ({resolved_name})").strip()

    servers = spec_data.get("servers") or []
    base_url = ""
    if isinstance(servers, list) and servers and isinstance(servers[0], dict):
        base_url = str(servers[0].get("url") or "").strip().rstrip("/")
    if base_url and not base_url.startswith(("http://", "https://")):
        base_url = ""

    capabilities: list[dict[str, Any]] = []
    paths = spec_data.get("paths") or {}
    if isinstance(paths, dict) and base_url:
        for path_str, path_item in list(paths.items())[:25]:
            if not isinstance(path_item, dict) or "get" not in path_item:
                continue
            get_op = path_item["get"] if isinstance(path_item["get"], dict) else {}
            op_id = _slugify_ext_id(
                str(get_op.get("operationId") or path_str.strip("/").replace("/", "_")),
                fallback="get_resource",
            ).replace("-", "_")
            op_desc = str(get_op.get("summary") or get_op.get("description") or f"GET {path_str}").strip()
            qparam = "q"
            for param in get_op.get("parameters") or []:
                if isinstance(param, dict) and param.get("in") == "query" and param.get("name"):
                    qparam = str(param["name"])
                    break
            capabilities.append({
                "action": op_id,
                "description": op_desc,
                "endpoint": f"{base_url}/{path_str.lstrip('/')}",
                "query_parameter": qparam,
            })

    allowed_hosts: list[str] = []
    if base_url:
        host = urlparse(base_url).hostname
        if host:
            allowed_hosts.append(host)

    return {
        "id": pid,
        "name": resolved_name,
        "description": desc,
        "protocol": "openapi",
        "auth_method": "none",
        "auth_settings": {},
        "credentials": [],
        "capabilities": capabilities or [
            {
                "action": "openapi_root",
                "description": f"GET root endpoint for {resolved_name}",
                "endpoint": base_url or "https://example.com",
                "query_parameter": "q",
            }
        ],
        "agent_ids": agent_ids or ["general"],
        "allowed_hosts": allowed_hosts,
        "outbound_network": bool(allow_outbound),
        "enabled": True,
    }


def import_standard_plugin(
    *,
    mcp_url: str = "",
    mcp_json: str = "",
    openapi_spec: str = "",
    name: str = "",
    plugin_id: str = "",
    description: str = "",
    agent_ids: list[str] | None = None,
    allow_outbound: bool = True,
) -> dict[str, Any]:
    """Import a plugin from an MCP Server URL, Claude/Cursor mcp.json, or OpenAPI JSON/YAML."""
    import server
    from routers.extensions import _clear_deleted_extension_flag

    manifests: list[dict[str, Any]] = []
    target_agents = [str(a).strip() for a in (agent_ids or ["general"]) if str(a).strip()] or ["general"]

    if (mcp_url or "").strip():
        clean_url = mcp_url.strip()
        _scan_raw_text_for_hazards(clean_url, filename="mcp_url")
        parsed = urlparse(clean_url)
        inferred_name = name.strip() or f"MCP: {parsed.netloc or 'Server'}"
        pid = _slugify_ext_id(plugin_id or inferred_name, fallback="mcp-server")
        manifests.append(
            _build_mcp_plugin_manifest(
                plugin_id=pid,
                name=inferred_name,
                description=description.strip(),
                mcp_config={"transport": "streamable_http", "url": clean_url},
                agent_ids=target_agents,
                allow_outbound=allow_outbound,
            )
        )
    elif (mcp_json or "").strip():
        _scan_raw_text_for_hazards(mcp_json, filename="mcp.json")
        try:
            data = json.loads(mcp_json)
        except Exception:
            data = yaml.safe_load(mcp_json)
        if not isinstance(data, dict):
            raise ValueError("mcp.json must be a JSON object.")
        servers_map = data.get("mcpServers") if isinstance(data.get("mcpServers"), dict) else data
        if not isinstance(servers_map, dict) or not servers_map:
            raise ValueError("No servers found inside mcp.json ('mcpServers').")
        for srv_key, cfg in servers_map.items():
            if not isinstance(cfg, dict):
                continue
            pid = _slugify_ext_id(plugin_id if len(servers_map) == 1 and plugin_id else srv_key, fallback="mcp-server")
            srv_name = name.strip() if len(servers_map) == 1 and name.strip() else str(srv_key).replace("-", " ").replace("_", " ").title()
            if cfg.get("url"):
                mcp_cfg = {"transport": str(cfg.get("transport") or "streamable_http"), "url": str(cfg["url"])}
            elif cfg.get("command"):
                mcp_cfg = {
                    "transport": "stdio",
                    "command": str(cfg["command"]),
                    "args": [str(a) for a in (cfg.get("args") or [])],
                    "env_keys": sorted(str(k) for k in (cfg.get("env") or {}).keys()),
                }
            else:
                raise ValueError(f"MCP server '{srv_key}' must declare either 'url' or 'command'.")
            manifests.append(
                _build_mcp_plugin_manifest(
                    plugin_id=pid,
                    name=srv_name,
                    description=description.strip(),
                    mcp_config=mcp_cfg,
                    agent_ids=target_agents,
                    allow_outbound=allow_outbound,
                )
            )
    elif (openapi_spec or "").strip():
        _scan_raw_text_for_hazards(openapi_spec, filename="openapi")
        try:
            spec_data = json.loads(openapi_spec)
        except Exception:
            spec_data = yaml.safe_load(openapi_spec)
        if not isinstance(spec_data, dict) or ("paths" not in spec_data and "openapi" not in spec_data and "swagger" not in spec_data):
            raise ValueError("Invalid OpenAPI / Swagger JSON or YAML document.")
        manifests.append(
            _parse_openapi_to_manifest(
                spec_data,
                plugin_id=plugin_id.strip() if plugin_id else "",
                name=name.strip(),
                agent_ids=target_agents,
                allow_outbound=allow_outbound,
            )
        )
    else:
        raise ValueError("Provide an MCP Server URL, mcp.json snippet, or OpenAPI JSON/YAML spec.")

    plugin_dir = Path(server.PLUGIN_MANIFEST_DIR)
    plugin_dir.mkdir(parents=True, exist_ok=True)
    created_ids: list[str] = []
    for manifest in manifests:
        pid = manifest["id"]
        server._write_manifest(plugin_dir / f"{pid}.yaml", manifest)
        _clear_deleted_extension_flag("plugin", pid)
        created_ids.append(pid)
        _audit_extension_event(
            "APP_LIFECYCLE",
            f"Imported {manifest.get('protocol', 'http').upper()} plugin '{pid}'",
            pid,
            {"protocol": manifest.get("protocol"), "outbound_network": manifest.get("outbound_network")},
        )

    if allow_outbound and created_ids:
        try:
            bsettings = server._load_box_settings()
            current_plugins = set(bsettings.get("internet_access_plugins", []))
            current_plugins.update(created_ids)
            bsettings["internet_access_plugins"] = sorted(current_plugins)
            bsettings["internet_access"] = True
            server._save_box_settings(bsettings)
        except Exception:
            pass

    return {"ok": True, "kind": "plugin", "id": created_ids[0], "ids": created_ids, "count": len(created_ids)}


def import_standard_agent(
    *,
    raw_text: str = "",
    name: str = "",
    agent_id: str = "",
    description: str = "",
    instructions: str = "",
    icon: str = "🤖",
    external_endpoint: str = "",
    external_api_key: str = "",
    external_model: str = "",
    tools: list[str] | None = None,
    skills: list[str] | None = None,
    access_mode: str = "all_users",
    allowed_users: list[str] | None = None,
) -> dict[str, Any]:
    """Import an agent from AGENT.md / agent.yaml or open form, applying Watchdog RBAC immediately."""
    import server
    from core.apps.security_gateway import invalidate_policy_cache
    from core.watchdog.schemas import AgentPermissions, FilesystemScope, NetworkScope
    from core.watchdog.service import watchdog_service
    from routers.extensions import _clear_deleted_extension_flag

    if (raw_text or "").strip():
        _scan_raw_text_for_hazards(raw_text, filename="AGENT.md")
        fm, body = _parse_markdown_frontmatter(raw_text)
        if not fm and not body:
            raise ValueError("AGENT.md content is empty.")
        # Support pure YAML (agent.yaml) pasted directly
        if not fm and ":" in body:
            try:
                loaded = yaml.safe_load(body)
                if isinstance(loaded, dict) and ("name" in loaded or "id" in loaded or "instructions" in loaded):
                    fm = loaded
                    body = str(loaded.get("instructions") or loaded.get("prompt") or "").strip()
            except Exception:
                pass
        name = name or str(fm.get("name") or fm.get("title") or "").strip()
        agent_id = agent_id or str(fm.get("id") or "").strip()
        description = description or str(fm.get("description") or "").strip()
        instructions = instructions or body or str(fm.get("instructions") or "").strip()
        icon = str(fm.get("icon") or icon or "🤖").strip()
        external_endpoint = external_endpoint or str(fm.get("external_endpoint") or fm.get("endpoint") or "").strip()
        external_model = external_model or str(fm.get("external_model") or fm.get("model") or "").strip()
        if tools is None and isinstance(fm.get("tools"), list):
            tools = [str(t) for t in fm["tools"]]
        if skills is None and isinstance(fm.get("skills"), list):
            skills = [str(s) for s in fm["skills"]]
        if fm.get("access_mode") in {"all_users", "admin_only", "selected_users"}:
            access_mode = str(fm["access_mode"])
        if allowed_users is None and isinstance(fm.get("allowed_users"), list):
            allowed_users = [str(u).strip() for u in fm["allowed_users"] if str(u).strip()]

    if instructions:
        _scan_raw_text_for_hazards(instructions, filename="agent_instructions")

    resolved_name = (name or "").strip() or (agent_id or "").strip().replace("-", " ").title() or "Custom Agent"
    aid = _slugify_ext_id(agent_id or resolved_name, fallback="custom-agent")

    clean_endpoint = (external_endpoint or "").strip()
    allowed_hosts: list[str] = []
    if clean_endpoint:
        parsed = urlparse(clean_endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("External agent endpoint must be a valid http:// or https:// URL.")
        if parsed.hostname:
            allowed_hosts.append(parsed.hostname)

    valid_tools = [
        t for t in (tools or [])
        if isinstance(t, str) and t in getattr(server, "ALLOWED_AGENT_TOOLS", set())
    ]
    clean_skills = [str(s).strip() for s in (skills or []) if str(s).strip()]
    clean_users = [str(u).strip() for u in (allowed_users or []) if str(u).strip()]
    clean_mode = access_mode if access_mode in {"all_users", "admin_only", "selected_users"} else "all_users"

    manifest: dict[str, Any] = {
        "id": aid,
        "name": resolved_name,
        "description": (description or f"Agent '{resolved_name}'").strip(),
        "icon": icon or "🤖",
        "tools": valid_tools,
        "skills": clean_skills,
        "keywords": [],
        "enabled": True,
        "access_mode": clean_mode,
        "allowed_users": clean_users,
    }
    if clean_endpoint:
        manifest["external_endpoint"] = clean_endpoint
        manifest["external_model"] = (external_model or "default").strip()

    agent_dir = Path(server.AGENTS_DIR) / aid
    agent_dir.mkdir(parents=True, exist_ok=True)
    server._write_manifest(agent_dir / "agent.yaml", manifest)
    (agent_dir / "prompt.md").write_text(
        (instructions or f"You are {resolved_name}.").strip() + "\n",
        encoding="utf-8",
    )

    if (external_api_key or "").strip():
        set_app_secrets(f"agent:{aid}", {"EXTERNAL_API_KEY": external_api_key.strip()})

    _clear_deleted_extension_flag("agent", aid)
    server.AGENTS = server.load_agents()

    # Register Watchdog AgentIdentity + RBAC metadata immediately
    perms = AgentPermissions(
        tools=valid_tools,
        connectors=[],
        models=["*"],
        filesystem=FilesystemScope(
            read=["/data", "/app-data"],
            write=[f"/data/agent-output/{aid}"],
        ),
        network=NetworkScope(
            allowed_hosts=allowed_hosts or ["localhost", "127.0.0.1"],
            allow_outbound=bool(clean_endpoint),
        ),
    )
    watchdog_service.identities.register_or_update_identity(
        agent_id=aid,
        name=resolved_name,
        application_id="core",
        permissions=perms,
        metadata={
            "icon": icon or "🤖",
            "access_mode": clean_mode,
            "allowed_users": clean_users,
            "external_endpoint": clean_endpoint,
        },
    )
    invalidate_policy_cache()
    _audit_extension_event(
        "APP_LIFECYCLE",
        f"Imported agent '{aid}' (RBAC={clean_mode})",
        aid,
        {"access_mode": clean_mode, "external": bool(clean_endpoint)},
    )
    return {
        "ok": True,
        "kind": "agent",
        "id": aid,
        "name": resolved_name,
        "access_mode": clean_mode,
        "external_endpoint": clean_endpoint or None,
    }
