"""



App Hub, plugins, apps install, sandbox, and extensions router for Perfient Core.



"""



import logging
import os
import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml







from fastapi import APIRouter, HTTPException, Request, Response



from fastapi.responses import RedirectResponse



from pydantic import BaseModel, Field







import server



from core.config import (



    APP_MANIFEST_DIR,



    APP_SANDBOX_DIR,



    BUILTIN_COMPOSE_APPS,



    BUILTIN_CORE_APPS,



    COOKIE_SECURE,



    EXTENSION_ID_PATTERN,



    PLUGIN_MANIFEST_DIR,



    SESSION_TTL_HOURS,



)







router = APIRouter(tags=["extensions"])











class ExtensionCreateRequest(BaseModel):

    model_config = {"extra": "allow"}

    kind: str = Field(min_length=1, max_length=20)

    values: dict[str, Any] = Field(default_factory=dict)











class ExtensionActionRequest(BaseModel):



    values: dict[str, Any] = Field(default_factory=dict)











@router.get("/api/extensions")



def list_extensions():



    if server.yaml is None:



        return {"plugins": [], "apps": []}



    server._ensure_builtin_app_manifests()

    plugin_manifest_dir = Path(server.PLUGIN_MANIFEST_DIR)

    app_manifest_dir = Path(server.APP_MANIFEST_DIR)

    plugins = [server._yaml_manifest(path) for path in sorted(plugin_manifest_dir.glob("*.yaml"))] if plugin_manifest_dir.is_dir() else []

    apps = [server._yaml_manifest(path) for path in sorted(app_manifest_dir.glob("*.yaml"))] if app_manifest_dir.is_dir() else []



    changed_routes = False



    for item in apps:



        if not item.get("id") or item.get("builtin") is True:



            continue



        try:



            derived = server._app_subdomain_from_name(str(item.get("name", "")))



        except HTTPException:



            continue



        collision = any(other.get("id") != item.get("id")



                        and str(other.get("target_subdomain", "")).lower() == derived for other in apps)



        if not collision and item.get("target_subdomain") != derived:



            item["target_subdomain"] = derived



            server._replace_manifest(app_manifest_dir / f"{item['id']}.yaml", item)



            changed_routes = True



    if changed_routes:



        try:



            server._sync_custom_app_frp_proxies()



        except HTTPException:



            logging.getLogger(__name__).exception("Could not refresh public routes after migrating app names")



    for item in plugins:



        if isinstance(item.get("id"), str) and EXTENSION_ID_PATTERN.fullmatch(item["id"]):



            item["connected"] = server._plugin_is_connected(str(item["id"]))



    for item in apps:



        if isinstance(item.get("id"), str) and EXTENSION_ID_PATTERN.fullmatch(item["id"]):



            item["installed"] = server._installed_app_container(str(item["id"]))



            item["running"] = server._installed_app_container(str(item["id"]), running_only=True)



            if item.get("builtin") is not True and item.get("sandbox_enabled") is True and (server._app_sandbox_config_dir(str(item["id"])) / ".env").is_file():



                try:



                    import docker



                    docker_client = docker.from_env(timeout=5)



                    try:



                        item["sandbox"] = server._app_sandbox_status(docker_client, str(item["id"]))



                    finally:



                        docker_client.close()



                except Exception:



                    item["sandbox"] = {"configured": True, "running": False, "status": "offline"}







    settings = server._load_box_settings()



    app_states = settings.get("app_states") or {}



    core_app_cards = []



    for app_id, defn in BUILTIN_CORE_APPS.items():



        is_enabled = app_states.get(app_id, True)



        core_app_cards.append({



            "id": app_id,



            "name": defn["name"],



            "description": defn["description"],



            "category": defn["category"],



            "builtin": True,



            "core_app": True,



            "enabled": is_enabled,



            "installed": True,



            "running": is_enabled,



        })







    all_apps = core_app_cards + [



        item for item in apps



        if item.get("id")



        and item.get("id") not in BUILTIN_CORE_APPS



        and item.get("id") not in {"activepieces", "dify", "hermes"}



        and not str(item.get("category", "")).lower().startswith("third-party")



    ]







    try:



        from core.apps.manager import app_manager



        pkg_apps = app_manager.list_apps()



        for pkg in pkg_apps:



            if not any(a.get("id") == pkg.manifest.id for a in all_apps):

                pkg_root = Path(pkg.path)
                frontend_entry = pkg.manifest.entrypoints.frontend
                has_frontend = (
                    (pkg_root / frontend_entry).is_file()
                    if frontend_entry
                    else (pkg_root / "frontend" / "index.html").is_file()
                ) or (getattr(pkg.manifest, "trust_tier", "") == "isolated_container")

                all_apps.append({



                    "id": pkg.manifest.id,



                    "name": pkg.manifest.name,



                    "description": pkg.manifest.description,
                    "release_notes": getattr(pkg.manifest, "release_notes", "") or "",



                    "version": pkg.manifest.version,



                    "author": pkg.manifest.author,



                    "category": pkg.manifest.category,



                    "icon": pkg.manifest.icon,



                    "tags": pkg.manifest.tags,



                    "enabled": pkg.enabled,



                    "installed": True,



                    "running": pkg.enabled,



                    "package": True,



                    "is_uninstalled_package": False,



                    "security_status": pkg.security_report.status.value,



                    "security_score": pkg.security_report.score,



                    "trust_tier": getattr(pkg.manifest, "trust_tier", "native_verified") or "native_verified",



                    "archetype": getattr(pkg.manifest, "archetype", "native_perfient") or "native_perfient",



                    "auto_adapted": bool(getattr(pkg.manifest, "auto_adapted", False)),



                    "source_framework": getattr(pkg.manifest, "source_framework", "") or "",



                    "access_mode": getattr(getattr(pkg.permissions, "access", None), "access_mode", "all_users"),



                    "require_auth": bool(getattr(getattr(pkg.permissions, "access", None), "require_auth", True)),



                    "outbound_network": bool(getattr(getattr(pkg.permissions, "network", None), "outbound", False)),



                    "ai_bridge_mode": str(getattr(pkg.permissions, "ai_bridge_mode", "none") or "none"),



                    "agents_count": pkg.agents_count,



                    "skills_count": pkg.skills_count,



                    "workflows_count": pkg.workflows_count,



                    "connectors_count": pkg.connectors_count,



                    "agents": pkg.agents,



                    "skills": pkg.skills,



                    "workflows": pkg.workflows,



                    "connectors": pkg.connectors,



                    "entrypoints": pkg.manifest.entrypoints.model_dump(),



                    "has_frontend": has_frontend,



                    "frontend_url": f"/apps/{pkg.manifest.id}/" if has_frontend else None,



                })







        

        # Aggregate connectors from installed apps into plugins

        for pkg in pkg_apps:

            if pkg.enabled:

                for conn in pkg.connectors:

                    conn_id = str(conn.get("id") or "").strip()

                    if not conn_id:

                        continue

                    if not any(str(p.get("id")) == conn_id for p in plugins):

                        plugin_entry = dict(conn)

                        plugin_entry["id"] = conn_id

                        plugin_entry["name"] = conn.get("name") or conn_id.title()

                        plugin_entry["description"] = conn.get("description") or f"Connector bundled with {pkg.manifest.name}."

                        plugin_entry["bundled"] = True

                        plugin_entry["source_app_id"] = pkg.manifest.id

                        plugin_entry["source_app_name"] = pkg.manifest.name

                        plugin_entry["enabled"] = True

                        plugin_entry["connected"] = (server._load_box_settings().get("plugin_states") or {}).get(conn_id, True)

                        plugin_entry.setdefault("capabilities", conn.get("capabilities", []))

                        plugins.append(plugin_entry)



        # Append packages present in packages/*.zip that are not currently installed



        uninstalled_pkgs = app_manager.list_uninstalled_packages()



        for upkg in uninstalled_pkgs:



            if not any(a.get("id") == upkg["id"] for a in all_apps):



                all_apps.append(upkg)



    except Exception as exc:



        logging.getLogger(__name__).warning("Error merging package apps: %s", exc)

    from core.runtime_manager import enrich_agent_runtime_fields
    from routers.system import _snapshot_docker_containers

    snap = _snapshot_docker_containers()
    enriched_agents = [
        {**agent_item, **enrich_agent_runtime_fields(agent_item, snap)}
        for agent_item in server.AGENTS.values()
    ]

    return {"plugins": [item for item in plugins if item.get("id")],

            "apps": all_apps,

            "agents": enriched_agents}











def _parse_extension_payload(kind: str, payload: ExtensionCreateRequest, allow_kind_override: bool = False) -> tuple[str, dict]:
    """Normalize form-based and AI raw_yaml extension payloads into (kind, values)."""
    dumped = payload.model_dump() if hasattr(payload, "model_dump") else dict(payload.__dict__)
    extras = {k: v for k, v in dumped.items() if k not in {"kind", "values"}}
    values = {**extras, **dict(payload.values)} if payload.values else extras
    if "raw_yaml" in values and isinstance(values["raw_yaml"], str) and values["raw_yaml"].strip():
        try:
            parsed = server.yaml.safe_load(values["raw_yaml"])
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid YAML syntax: {e}")
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=400, detail="Configuration must be a YAML or JSON object mapping.")
        parsed_kind = parsed.pop("kind", None)
        if allow_kind_override and not kind and parsed_kind:
            kind = str(parsed_kind).strip().lower()
        for k, v in values.items():
            if k != "raw_yaml" and v is not None and k not in parsed:
                parsed[k] = v
        values = parsed

    if kind == "plugin" and "auth_settings" not in values:
        auth_keys = {
            "api_key_location", "header_name", "query_name", "oauth_flow",
            "oauth_authorize_url", "oauth_token_url", "oauth_client_auth_method",
            "oauth_scopes", "oauth_client_id",
        }
        found_settings = {k: values.pop(k) for k in list(values.keys()) if k in auth_keys}
        if found_settings:
            values["auth_settings"] = found_settings

    return kind, values


def _clear_deleted_extension_flag(kind: str, item_id: str, agent_id: str = "") -> None:
    """Ensure re-created extensions are not hidden by prior deletion markers in box settings."""
    try:
        bsettings = server._load_box_settings()
        changed = False
        if kind == "agent":
            deleted = list(bsettings.get("deleted_agents") or [])
            if item_id in deleted:
                bsettings["deleted_agents"] = [x for x in deleted if x != item_id]
                changed = True
        elif kind == "skill":
            deleted = list(bsettings.get("deleted_skills") or [])
            keys = {item_id, f"{agent_id}:{item_id}"} if agent_id else {item_id}
            filtered = [x for x in deleted if x not in keys]
            if len(filtered) != len(deleted):
                bsettings["deleted_skills"] = filtered
                changed = True
        elif kind == "plugin":
            deleted = list(bsettings.get("deleted_plugins") or [])
            if item_id in deleted:
                bsettings["deleted_plugins"] = [x for x in deleted if x != item_id]
                changed = True
        if changed:
            server._save_box_settings(bsettings)
    except Exception:
        pass


@router.post("/api/extensions")
def create_extension(request: Request, payload: ExtensionCreateRequest):
    server._require_app_hub_session(request)
    if server.yaml is None:
        raise HTTPException(status_code=503, detail="YAML support is unavailable.")

    kind = payload.kind.strip().lower()
    kind, values = _parse_extension_payload(kind, payload, allow_kind_override=True)

    client_secret = values.pop("oauth_client_secret", "")
    if client_secret and (kind != "plugin" or values.get("auth_method") != "oauth2"):
        raise HTTPException(status_code=400, detail="An OAuth client secret is only valid for OAuth 2.0 plugins.")
    if not isinstance(client_secret, str) or len(client_secret) > 8192:
        raise HTTPException(status_code=400, detail="OAuth client secret must be text and at most 8192 characters.")

    if kind == "workflow":
        import core.config as _core_config  # noqa: F401
        from workflows.engine import workflow_engine
        from workflows.models import WorkflowDefinition
        try:
            workflow_def = WorkflowDefinition.model_validate(values)
            workflow_engine.register_workflow(workflow_def)
            return {"status": "created", "kind": "workflow", "id": workflow_def.id, "workflow": workflow_def.model_dump()}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid workflow configuration: {exc}")

    value, target = server._new_extension_manifest(kind, values)

    with server.EXTENSION_WRITE_LOCK:
        if kind == "agent":
            if target.exists():
                raise HTTPException(status_code=409, detail="An agent with this ID already exists.")
            target.mkdir(parents=True, exist_ok=False)
            try:
                server._write_manifest(target / "agent.yaml", value["manifest"])
                (target / "prompt.md").write_text(value["instructions"] + "\n", encoding="utf-8")
            except Exception:
                shutil.rmtree(target, ignore_errors=True)
                raise
            _clear_deleted_extension_flag("agent", value["manifest"]["id"])
            server.AGENTS = server.load_agents()

        elif kind == "skill":
            if target.exists():
                raise HTTPException(status_code=409, detail="A skill with this ID already exists.")
            target.parent.mkdir(parents=True, exist_ok=True)
            frontmatter = server.yaml.safe_dump(value["frontmatter"], allow_unicode=True, sort_keys=False).strip()
            agent_id = value["frontmatter"].get("agent_id") or values.get("agent_id") or "general"
            agent_manifest_path = Path(server.AGENTS_DIR) / agent_id / "agent.yaml"
            skill_name = value["frontmatter"]["name"]
            try:
                target.write_text(f"---\n{frontmatter}\n---\n{value['instructions'].strip()}\n", encoding="utf-8")
                if agent_manifest_path.is_file():
                    agent_manifest = server._yaml_manifest(agent_manifest_path)
                    skills = agent_manifest.setdefault("skills", [])
                    if skill_name not in skills:
                        skills.append(skill_name)
                    server._replace_manifest(agent_manifest_path, agent_manifest)
            except Exception:
                target.unlink(missing_ok=True)
                raise
            _clear_deleted_extension_flag("skill", skill_name, agent_id=agent_id)
            server.AGENTS = server.load_agents()

        else:
            server._write_manifest(target, value)
            if kind == "plugin":
                _clear_deleted_extension_flag("plugin", value["id"])
                if client_secret:
                    server._store_plugin_credentials(value["id"], "oauth2", {"CLIENT_SECRET": client_secret}, {"connected": False})
                try:
                    bsettings = server._load_box_settings()
                    current_plugins = set(bsettings.get("internet_access_plugins", []))
                    current_plugins.add(value["id"])
                    bsettings["internet_access_plugins"] = sorted(current_plugins)
                    bsettings["internet_access"] = True
                    server._save_box_settings(bsettings)
                except Exception:
                    pass

    created_id = (
        value.get("manifest", {}).get("id")
        or value.get("frontmatter", {}).get("name")
        or value.get("id")
    )
    return {"ok": True, "kind": kind, "id": created_id}


@router.get("/api/extensions/apps/resolve-host")
def resolve_custom_app_host_endpoint(host: str, request: Request):
    """Nginx auth_request endpoint for resolving installed custom app subdomains."""
    return server.resolve_custom_app_host(host, request)


@router.get("/api/extensions/apps/consume-launch")
def consume_app_launch_endpoint(host: str, ticket: str):
    """Exchange a one-time app launch ticket for an app-scoped session cookie."""
    return server.consume_app_launch(host, ticket)


@router.put("/api/extensions/{kind}/{item_id}")
def update_extension(kind: str, item_id: str, request: Request, payload: ExtensionCreateRequest):
    server._require_app_hub_session(request)
    if server.yaml is None:
        raise HTTPException(status_code=503, detail="YAML support is unavailable.")

    kind = kind.strip().lower()
    kind, values = _parse_extension_payload(kind, payload, allow_kind_override=False)

    if kind == "workflow":
        import core.config as _core_config  # noqa: F401
        from workflows.engine import workflow_engine
        from workflows.models import WorkflowDefinition
        try:
            values["id"] = item_id
            workflow_def = WorkflowDefinition.model_validate(values)
            workflow_engine.register_workflow(workflow_def)
            return {"status": "updated", "kind": "workflow", "id": item_id, "workflow": workflow_def.model_dump()}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid workflow configuration: {exc}")

    if not EXTENSION_ID_PATTERN.fullmatch(item_id):
        raise HTTPException(status_code=400, detail="Invalid item ID.")

    values["id"] = item_id
    client_secret = values.pop("oauth_client_secret", "")
    if client_secret and (kind != "plugin" or values.get("auth_method") != "oauth2"):
        raise HTTPException(status_code=400, detail="An OAuth client secret is only valid for OAuth 2.0 plugins.")
    if not isinstance(client_secret, str) or len(client_secret) > 8192:
        raise HTTPException(status_code=400, detail="OAuth client secret must be text and at most 8192 characters.")

    if kind == "plugin":
        old_plugin = server._yaml_manifest(Path(server.PLUGIN_MANIFEST_DIR) / f"{item_id}.yaml")
        old_secret_data = server._load_plugin_credentials(item_id)
        values.setdefault("auth_method", old_plugin.get("auth_method", "none"))
        values.setdefault("auth_settings", old_plugin.get("auth_settings", {}))
        values.setdefault("agent_ids", old_plugin.get("agent_ids", []))

    elif kind == "agent":
        old_agent = server._yaml_manifest(Path(server.AGENTS_DIR) / item_id / "agent.yaml")
        values.setdefault("enabled", old_agent.get("enabled", True))

    elif kind == "skill":
        skill_path = Path(server.SKILLS_DIR) / f"{item_id}.md"
        legacy_skill_path = Path(server.AGENTS_DIR) / str(values.get("agent_id", "")) / "skills" / f"{item_id}.md"
        existing_skill_path = skill_path if skill_path.is_file() else legacy_skill_path
        match = re.match(r"^---\s*\n(.*?)\n---", existing_skill_path.read_text(encoding="utf-8"), re.DOTALL) if existing_skill_path.is_file() else None
        old_skill_frontmatter = server.yaml.safe_load(match.group(1)) if match and server.yaml else {}
        values.setdefault("enabled", (old_skill_frontmatter or {}).get("enabled", True))

    elif kind == "app":
        existing_app = server._yaml_manifest(Path(server.APP_MANIFEST_DIR) / f"{item_id}.yaml")
        if existing_app.get("builtin") is True:
            raise HTTPException(status_code=403, detail="Built-in app profiles are managed by Perfient.")
        if existing_app.get("sandbox_enabled") is True and values.get("sandbox_enabled") is not True:
            if (server._app_sandbox_config_dir(item_id) / ".env").is_file():
                raise HTTPException(status_code=409, detail="Remove this app's sandbox before disabling sandbox provisioning.")

    value, target = server._new_extension_manifest(kind, values)

    with server.EXTENSION_WRITE_LOCK:
        if kind == "agent":
            if item_id == "general" or not target.is_dir():
                raise HTTPException(status_code=404, detail="Agent not found or cannot be edited.")
            server._replace_manifest(target / "agent.yaml", value["manifest"])
            (target / "prompt.md").write_text(value["instructions"] + "\n", encoding="utf-8")
            server.AGENTS = server.load_agents()

        elif kind == "skill":
            skill_agent_id = value["frontmatter"].get("agent_id") or values.get("agent_id") or ""
            legacy_target = Path(server.AGENTS_DIR) / str(skill_agent_id) / "skills" / f"{item_id}.md"
            if not target.is_file() and not legacy_target.is_file():
                raise HTTPException(status_code=404, detail="Skill not found.")
            target.parent.mkdir(parents=True, exist_ok=True)
            frontmatter = server.yaml.safe_dump(value["frontmatter"], allow_unicode=True, sort_keys=False).strip()
            target.write_text(f"---\n{frontmatter}\n---\n{value['instructions'].strip()}\n", encoding="utf-8")
            if legacy_target != target and legacy_target.is_file():
                legacy_target.unlink(missing_ok=True)
            server.AGENTS = server.load_agents()

        else:
            if not target.is_file():
                raise HTTPException(status_code=404, detail=f"{kind.title()} not found.")
            if kind == "app" and server._installed_app_container(item_id, fail_closed=True):
                raise HTTPException(status_code=409, detail="Uninstall this app before editing its profile.")
            if kind == "plugin":
                old_plugin = server._yaml_manifest(target)
                old_method = old_plugin.get("auth_method", "none")
                new_method = value.get("auth_method", "none")
                auth_changed = (
                    old_method != new_method
                    or old_plugin.get("auth_settings") != value.get("auth_settings")
                    or old_plugin.get("credentials") != value.get("credentials")
                )
                if client_secret:
                    server._store_plugin_credentials(item_id, "oauth2", {"CLIENT_SECRET": client_secret}, {"connected": False})
                elif old_method == "oauth2" and new_method == "oauth2" and auth_changed:
                    old_values = old_secret_data.get("values", {}) if isinstance(old_secret_data, dict) else {}
                    saved_secret = server._oauth_client_secret(old_values) if isinstance(old_values, dict) else ""
                    if saved_secret:
                        server._store_plugin_credentials(item_id, "oauth2", {"CLIENT_SECRET": saved_secret}, {"connected": False})
                elif auth_changed:
                    server._plugin_secret_path(item_id).unlink(missing_ok=True)
            server._replace_manifest(target, value)

    return {"ok": True, "kind": kind, "id": item_id}











@router.delete("/api/extensions/{kind}/{item_id}")
async def delete_extension(kind: str, item_id: str, request: Request, agent_id: str | None = None):
    server._require_app_hub_session(request)
    if not EXTENSION_ID_PATTERN.fullmatch(item_id):
        raise HTTPException(status_code=400, detail="Invalid item ID.")
    kind = kind.strip().lower()
    if kind in ("app", "apps"):
        kind = "app"
    elif kind in ("agent", "agents"):
        kind = "agent"
    elif kind in ("skill", "skills"):
        kind = "skill"
    elif kind in ("plugin", "plugins"):
        kind = "plugin"

    values = {}
    try:
        body = await request.json()
        if isinstance(body, dict):
            values = body
    except Exception:
        pass
    if agent_id and "agent_id" not in values:
        values["agent_id"] = agent_id

    settings = server._load_box_settings()

    with server.EXTENSION_WRITE_LOCK:
        if kind == "agent":
            if item_id == "general":
                raise HTTPException(status_code=400, detail="The General agent cannot be deleted.")
            deleted_agents = settings.get("deleted_agents") or []
            if item_id not in deleted_agents:
                deleted_agents.append(item_id)
            settings["deleted_agents"] = deleted_agents
            server._save_box_settings(settings)

            target = Path(server.AGENTS_DIR) / item_id
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            server.AGENTS = server.load_agents()

        elif kind == "skill":
            a_id = str(values.get("agent_id") or agent_id or "")
            deleted_skills = settings.get("deleted_skills") or []
            if item_id not in deleted_skills:
                deleted_skills.append(item_id)
            if a_id and f"{a_id}:{item_id}" not in deleted_skills:
                deleted_skills.append(f"{a_id}:{item_id}")
            settings["deleted_skills"] = deleted_skills
            server._save_box_settings(settings)

            target = Path(server.SKILLS_DIR) / f"{item_id}.md"
            if target.is_file():
                target.unlink(missing_ok=True)
            if a_id:
                legacy_target = Path(server.AGENTS_DIR) / a_id / "skills" / f"{item_id}.md"
                if legacy_target.is_file():
                    legacy_target.unlink(missing_ok=True)
            server.AGENTS = server.load_agents()

        elif kind == "plugin":
            manifest_path = Path(server.PLUGIN_MANIFEST_DIR) / f"{item_id}.yaml"
            existing_manifest = server._yaml_manifest(manifest_path) if manifest_path.is_file() else {}
            if existing_manifest.get("builtin") is True:
                raise HTTPException(
                    status_code=403,
                    detail="Built-in platform service plugins cannot be deleted. Use Disconnect to stop the service.",
                )
            deleted_plugins = settings.get("deleted_plugins") or []
            if item_id not in deleted_plugins:
                deleted_plugins.append(item_id)
            settings["deleted_plugins"] = deleted_plugins
            server._save_box_settings(settings)

            if manifest_path.is_file():
                manifest_path.unlink(missing_ok=True)

        elif kind == "app":
            from core.apps.manager import app_manager
            try:
                app_manager.uninstall_app(item_id)
            except Exception:
                pass

        elif kind == "workflow":
            from routers.workflows import delete_workflow
            return delete_workflow(item_id)

    return {"ok": True, "deleted": True, "kind": kind, "id": item_id}

EXTENSION_SPECS: dict[str, dict[str, str]] = {
    "agent": {
        "title": "Agent Specification",
        "description": "Full schema and instructions for creating custom PerfientOS Agents (stored in data/agents/<agent-id>/).",
        "filename": "agent_specification.md",
        "template_filename": "starter-agent.yaml",
        "prompt": """You are an expert AI engineer building an Agent for PerfientOS.

Target Agent ID: <agent-id> (lowercase letters, digits, hyphens, underscores; e.g., support-analyst)
Target Name: <Agent Name> (e.g., Support Analyst)
Role: <Describe the agent's responsibilities>

Available built-in tools (only use allowed tool IDs):
- Filesystem: list_files, search_files, read_file, file_info, count_image_files
- Documents / RAG: index_documents, search_documents, read_document, list_documents
- Email / Comms: list_email_accounts, sync_inbox, read_inbox_emails, get_inbox_email, send_email, list_email_messages, list_whatsapp_accounts, send_whatsapp, read_whatsapp_messages, sync_whatsapp

Created agents are stored under `data/agents/<agent-id>/` (`agent.yaml` + `prompt.md`).

Generate the complete YAML configuration:
id: <agent-id>
name: <Agent Name>
description: <Description>
icon: 🤖
tools:
  - list_files
  - search_documents
keywords:
  - <keyword>
skills: []
instructions: |
  Define the agent's persona, constraints, workflow, and output style.""",
        "template": """id: custom-assistant
name: Custom Assistant
description: A specialized assistant for task automation and research.
icon: 🤖
tools:
  - list_files
  - search_documents
  - read_document
keywords:
  - assistant
  - research
skills: []
instructions: |
  # Role & Objective
  You are a specialized assistant running on PerfientOS.

  ## Guidelines
  - Maintain a helpful, concise, and structured communication style.
  - Prioritize user safety and verify outputs before answering.
""",
    },
    "skill": {
        "title": "Skill Specification",
        "description": "Full schema and instructions for creating reusable Skills for PerfientOS Agents (stored in data/skills/<skill-id>.md).",
        "filename": "skill_specification.md",
        "template_filename": "starter-skill.yaml",
        "prompt": """You are an expert AI prompt engineer creating a reusable Skill for PerfientOS agents.

Target Skill ID: <skill-id> (lowercase letters, digits, hyphens, underscores; e.g., ticket-summarizer)
Target Agent ID: <agent-id> (existing agent ID, e.g., general, coding, support-specialist)
Target Name: <Skill Name> (e.g., Ticket Summarizer)

Created skills are stored as Markdown with YAML frontmatter in `data/skills/<skill-id>.md`.
Note: Skill instructions must be pure guidance text (avoid embedded code blocks with bash/python/powershell, curl/wget, or external URLs).

Generate the YAML configuration:
id: <skill-id>
agent_id: <agent-id>
name: <Skill Name>
description: <Description of skill>
tools: []
triggers:
  - summarize
  - ticket
instructions: |
  Write clear step-by-step instructions and edge-case handling rules for this skill.""",
        "template": """id: quick-summarizer
agent_id: general
name: Quick Summarizer
description: Summarizes lengthy messages and documents into concise key bullet points.
tools: []
triggers:
  - summarize
  - summary
  - tldr
instructions: |
  When triggered with a block of text or notes:
  1. Extract the main objective or core topic.
  2. List up to 3-5 critical key takeaways.
  3. Include any explicit action items or deadlines mentioned.
""",
    },
    "plugin": {
        "title": "Plugin / Connector Specification",
        "description": "Full schema and instructions for creating external service Connectors / Plugins (stored in data/plugins/<plugin-id>.yaml).",
        "filename": "plugin_connector_specification.md",
        "template_filename": "starter-plugin.yaml",
        "prompt": """You are an expert integration engineer creating an external Plugin / Connector for PerfientOS.

Target Plugin ID: <plugin-id> (lowercase letters, digits, hyphens, underscores; e.g., github-connector)
Service Name: <Service Name> (e.g., GitHub API)
Auth Method: api_key  # none | api_key | oauth2 | bearer | basic | custom_header

Created plugins are stored in `data/plugins/<plugin-id>.yaml`.
Each capability needs a lowercase `action`, `description`, public HTTPS `endpoint`, and `query_parameter`.
If `result_enrichment` is provided, include `items_path`, `id_field`, `detail_endpoint_template` (with `{id}`), and `max_items` (1-5).

Generate the YAML configuration:
id: <plugin-id>
name: <Service Name>
description: <Description of integration>
auth_method: api_key
auth_settings:
  api_key_location: header
  header_name: Authorization
credentials:
  - label: API Token
    variable_name: API_TOKEN
    placeholder: Enter your token...
capabilities:
  - action: search_data
    description: Search external records
    endpoint: https://api.example.com/v1/search
    query_parameter: q
agent_ids:
  - general""",
        "template": """id: github-connector
name: GitHub Connector
description: Read-only repository issue and pull request inspection.
auth_method: api_key
auth_settings:
  api_key_location: header
  header_name: Authorization
credentials:
  - label: Personal Access Token
    variable_name: GITHUB_TOKEN
    placeholder: ghp_xxxxxxxxxxxxxxxxxxxx
capabilities:
  - action: search_issues
    description: Search open repository issues
    endpoint: https://api.github.com/search/issues
    query_parameter: q
agent_ids:
  - general
""",
    },
    "workflow": {
        "title": "Workflow Specification",
        "description": "Full schema, building blocks, scheduling presets, and instructions for creating automated workflows in PerfientOS (engine in data/workflows/).",
        "filename": "WORKFLOW_SPEC.md",
        "template_filename": "starter-workflow.yaml",
        "prompt": """You are an expert systems automation engineer designing an automated Workflow for PerfientOS.

Target Workflow ID: <workflow-id> (e.g., nightly-data-sync)
Target Name: <Workflow Name> (e.g., Nightly Data Synchronization)
Category: Automation / Business Intelligence / Developer Tools
Trigger: manual | scheduled | event
Schedule (if scheduled): "0 9 * * 1-5" (cron expression)
Event Trigger (if event): file_uploaded | document_scanned | ticket_created | code_pushed
Output Destination:
  type: storage | chat | notification | webhook
  path: /data/Documents/Reports
  label: Perfient Storage
  description: Where output artifact or summary is deposited

Steps:
  - id: step_1
    name: Step Name
    type: tool | model | approval | condition | webhook
    config: ...
    next_step: step_2

Generate the complete workflow YAML configuration.""",
        "template": """id: custom-workflow
name: Custom Automation Pipeline
description: Multi-step pipeline with tool execution, AI model generation, and human verification checkpoint.
category: Automation
enabled: true
trigger_type: scheduled
schedule: "0 9 * * 1-5"
event_trigger: ""
output_destination:
  type: storage
  path: /data/Documents/Summaries
  label: "Perfient Storage: /data/Documents/Summaries"
  description: "Saves analysis summary and activity logs directly into enterprise storage."
initial_step: discover_data
steps:
  - id: discover_data
    name: Locate Inbound Data Files
    type: tool
    config:
      tool: list_files
      path_arg: folder_path
    next_step: analyze_content
  - id: analyze_content
    name: AI Content Analysis & Synthesis
    type: model
    config:
      task: chat
      system_prompt: "You are an enterprise analysis agent. Synthesize the findings and flag any anomalies."
    next_step: verify_results
  - id: verify_results
    name: Human Verification Checkpoint
    type: approval
    config:
      prompt: "Review generated synthesis before finalizing."
    next_step: null
""",
    },
}


def _find_doc_file(filename: str) -> Path | None:
    current = Path(__file__).resolve()
    candidates = [
        current.parent.parent / "docs" / filename,
        current.parent / "docs" / filename,
        Path("/app/docs") / filename,
        Path("/docs") / filename,
        current.parent.parent.parent / "docs" / filename,
        current.parent.parent / filename,
        Path("/host-root/home/perfientadmin/perfientos/docs") / filename,
        Path("/host-root/home/perfientadmin/perfientos/src/docs") / filename,
        Path("/host-root/opt/perfient/docs") / filename,
        Path("/host-root/opt/perfient/src/docs") / filename,
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
        if cand.parent.is_dir():
            target_lower = filename.lower()
            try:
                for child in cand.parent.iterdir():
                    if child.is_file() and child.name.lower() == target_lower:
                        return child
            except Exception:
                pass

    host_home = Path("/host-root/home")
    if host_home.is_dir():
        try:
            for user_dir in host_home.iterdir():
                if user_dir.is_dir():
                    for sub in ["perfientos", "perfient", "perfient-stack"]:
                        doc_dir = user_dir / sub / "docs"
                        if (doc_dir / filename).is_file():
                            return doc_dir / filename
                        src_doc_dir = user_dir / sub / "src" / "docs"
                        if (src_doc_dir / filename).is_file():
                            return src_doc_dir / filename
        except Exception:
            pass

    return None


def resolve_spec_markdown(kind: str) -> str:
    """Resolve the Markdown specification document for an extension kind."""
    norm_kind = kind.lower().strip()
    spec = EXTENSION_SPECS.get(norm_kind)
    if not spec:
        return ""

    doc_filename = spec.get("filename") or f"{norm_kind}_spec.md"
    doc_path = _find_doc_file(doc_filename)
    if not doc_path and norm_kind == "workflow":
        doc_path = _find_doc_file("WORKFLOW_SPEC.md")

    if doc_path and doc_path.is_file():
        content = doc_path.read_text(encoding="utf-8")
        if content.strip():
            return content

    return (
        f"# PerfientOS {spec['title']}\n\n"
        f"{spec['description']}\n\n"
        f"## AI Generation Instructions\n\n"
        f"{spec['prompt']}\n\n"
        f"## Starter Template (`{spec['template_filename']}`)\n\n"
        f"```yaml\n{spec['template'].rstrip()}\n```\n"
    )


@router.get("/api/extensions/specs/{kind}")
def get_extension_spec(kind: str, download: bool = False, target: str = "doc"):
    kind = kind.lower().strip()
    spec = EXTENSION_SPECS.get(kind)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Specification for '{kind}' not found.")

    if download:
        if target == "template":
            return Response(
                content=spec["template"],
                media_type="text/yaml; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{spec["template_filename"]}"'},
            )
        doc_filename = spec.get("filename") or f"{kind}_spec.md"
        content = resolve_spec_markdown(kind)
        return Response(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{doc_filename}"'},
        )

    spec_data = dict(spec)
    spec_data["doc_content"] = resolve_spec_markdown(kind)
    return spec_data


@router.get("/api/extensions/specs/{kind}/doc")
def get_extension_spec_doc(kind: str, download: bool = False):
    """Retrieve or download the specification markdown document for an extension kind."""
    norm_kind = kind.lower().strip()
    spec = EXTENSION_SPECS.get(norm_kind)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Specification for '{norm_kind}' not found.")
    content = resolve_spec_markdown(norm_kind)
    if download:
        doc_filename = spec.get("filename") or f"{norm_kind}_spec.md"
        return Response(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{doc_filename}"'},
        )
    return {
        "markdown": content,
        "filename": spec.get("filename") or f"{norm_kind}_spec.md",
        "title": spec.get("title", ""),
    }


@router.get("/api/extensions/specs/{kind}/template")
def get_extension_spec_template(kind: str, download: bool = False):
    """Retrieve or download the starter YAML template for an extension kind."""
    norm_kind = kind.lower().strip()
    spec = EXTENSION_SPECS.get(norm_kind)
    if not spec:
        raise HTTPException(status_code=404, detail=f"Specification for '{norm_kind}' not found.")
    if download:
        return Response(
            content=spec["template"],
            media_type="text/yaml; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{spec["template_filename"]}"'},
        )
    return {
        "template": spec["template"],
        "template_filename": spec["template_filename"],
    }

# ===========================================================================
# App Hub Interconnections Mesh & Cross-Functional Plugin Integration API
# ===========================================================================

class InterconnectionToggleRequest(BaseModel):
    source_type: str = Field(min_length=1, max_length=30)
    source_id: str = Field(min_length=1, max_length=100)
    target_type: str = Field(min_length=1, max_length=30)
    target_id: str = Field(min_length=1, max_length=100)
    enabled: bool = True


DEFAULT_PLUGIN_CAPABILITIES = {
    "imap-engine": ["list_email_accounts", "sync_inbox", "read_inbox_emails", "get_inbox_email", "mark_as_read"],
    "postfix-smtp": ["send_email", "list_email_messages", "verify_mta", "flush_queue"],
    "whatsapp-gateway": ["list_whatsapp_accounts", "send_whatsapp", "read_whatsapp_messages", "sync_whatsapp"],
    "email-dispatch": ["send_ticket_update", "dispatch_survey", "notify_customer"],
    "webhook-bridge": ["forward_event", "sync_crm_ticket", "ping_endpoint"],
    "exif-enrichment-service": ["parse_exif", "extract_gps", "read_lens_data"],
    "lemonade-diffusion-bridge": ["generate_image", "image_to_image", "upscale"],
    "s3-archive-sync": ["upload_archive", "download_archive", "list_bucket"],
    "git-repository-bridge": ["commit", "diff", "branch", "push_remote"],
    "model-router-gateway": ["chat_completion", "generate_embeddings", "vision_analysis"],
    "searxng": ["web_search", "search_docs"],
}


def _get_interconnections_path() -> Path:
    base = Path(getattr(server, "EXTENSION_DATA_DIR", "/opt/perfient/data"))
    p = base / "interconnections.json"
    if not p.parent.is_dir():
        p = Path(server.DATA_DIR) / ".perfient" / "interconnections.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


DEFAULT_PLUGIN_INTERCONNECTIONS = {
    "imap-engine": {
        "apps": ["communication-hub", "customer-support"],
        "agents": ["comms-specialist", "support-specialist"],
        "skills": ["email-inbox-triage", "ticket-triage"],
        "workflows": ["comm-hub-intelligence"]
    },
    "postfix-smtp": {
        "apps": ["communication-hub", "customer-support"],
        "agents": ["support-specialist", "comms-specialist"],
        "skills": ["escalation-policy"],
        "workflows": ["customer-support-followup"]
    },
    "whatsapp-gateway": {
        "apps": ["communication-hub", "customer-support"],
        "agents": ["comms-specialist", "support-specialist"],
        "skills": ["email-inbox-triage", "ticket-triage"],
        "workflows": ["comm-hub-intelligence"]
    },
    "email-dispatch": {
        "apps": ["customer-support", "communication-hub"],
        "agents": ["support-specialist", "comms-specialist"],
        "skills": ["ticket-triage"],
        "workflows": ["customer-support-followup", "customer-support-triage"]
    },
    "webhook-bridge": {
        "apps": ["customer-support", "code"],
        "agents": ["support-specialist", "coding"],
        "skills": ["escalation-policy", "code-syntax-check"],
        "workflows": ["customer-support-triage", "automated-code-review"]
    },
    "exif-enrichment-service": {
        "apps": ["photos", "files"],
        "agents": ["visual-cataloger", "document-curator"],
        "skills": ["photo-metadata-extraction", "timeline-indexing"],
        "workflows": ["photo-album-curation"]
    },
    "lemonade-diffusion-bridge": {
        "apps": ["media", "photos", "chat"],
        "agents": ["creative-producer"],
        "skills": ["visual-asset-generation", "prompt-styling"],
        "workflows": ["media-generation-pipeline"]
    },
    "s3-archive-sync": {
        "apps": ["files", "photos"],
        "agents": ["document-curator"],
        "skills": ["storage-indexing", "document-classification"],
        "workflows": ["doc-ingest-summary", "document-ingestion-rag"]
    },
    "git-repository-bridge": {
        "apps": ["code"],
        "agents": ["coding"],
        "skills": ["code-architecture", "code-refactor", "codebase-review"],
        "workflows": ["automated-code-review"]
    },
    "model-router-gateway": {
        "apps": ["chat", "code", "customer-support"],
        "agents": ["general", "coding", "business-analyst"],
        "skills": ["knowledge-base-qa"],
        "workflows": ["executive-document-brief"]
    },
    "searxng": {
        "apps": ["chat", "code", "customer-support"],
        "agents": ["general", "coding", "business-analyst", "support-specialist"],
        "skills": [],
        "workflows": []
    }
}

def _load_interconnections_matrix() -> dict:
    import json
    path = _get_interconnections_path()
    stored = {}
    candidate_paths = [path]
    if not path.is_file():
        ext_base = Path(getattr(server, "EXTENSION_DATA_DIR", "/opt/perfient/data"))
        candidate_paths.extend([
            ext_base / "apps" / "interconnections.json",
            Path("/app-apps/interconnections.json"),
        ])
    for cand in candidate_paths:
        if cand.is_file():
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    stored = json.load(f)
                break
            except Exception:
                stored = {}

    matrix = {
        "plugins": stored.get("plugins") if isinstance(stored.get("plugins"), dict) else {},
        "apps": stored.get("apps") if isinstance(stored.get("apps"), dict) else {},
        "agents": stored.get("agents") if isinstance(stored.get("agents"), dict) else {},
        "skills": stored.get("skills") if isinstance(stored.get("skills"), dict) else {},
        "workflows": stored.get("workflows") if isinstance(stored.get("workflows"), dict) else {},
    }

    try:
        exts = list_extensions()
        for p in exts.get("plugins", []):
            pid = str(p.get("id", "")).strip()
            if not pid:
                continue
            def_conns = DEFAULT_PLUGIN_INTERCONNECTIONS.get(pid, {})
            if pid not in matrix["plugins"]:
                src_app = p.get("source_app_id")
                init_apps = list(def_conns.get("apps", []))
                if src_app and src_app not in init_apps:
                    init_apps.append(src_app)
                matrix["plugins"][pid] = {
                    "apps": init_apps,
                    "agents": list(set(list(p.get("agent_ids") or []) + list(def_conns.get("agents", [])))),
                    "skills": list(def_conns.get("skills", [])),
                    "workflows": list(def_conns.get("workflows", [])),
                }
            else:
                # Merge defaults if fields are empty
                cur = matrix["plugins"][pid]
                for cat in ["apps", "agents", "skills", "workflows"]:
                    if not cur.get(cat) and def_conns.get(cat):
                        cur[cat] = list(def_conns[cat])
            for aid in matrix["plugins"][pid].get("apps", []):
                matrix["apps"].setdefault(aid, {"plugins": [], "agents": [], "skills": []})
                if pid not in matrix["apps"][aid]["plugins"]:
                    matrix["apps"][aid]["plugins"].append(pid)

        agents = server.load_agents() if hasattr(server, "load_agents") else {}
        for aid, ag in agents.items():
            if aid not in matrix["agents"]:
                ag_tools = ag.get("tools") or []
                connected_plugs = [p.get("id") for p in exts.get("plugins", []) if p.get("id") in ag_tools or aid in (p.get("agent_ids") or [])]
                matrix["agents"][aid] = {
                    "plugins": connected_plugs,
                    "skills": [s.get("name") for s in ag.get("skills", [])],
                    "tools": list(ag_tools),
                }
                for pid in connected_plugs:
                    matrix["plugins"].setdefault(pid, {"apps": [], "agents": [], "skills": [], "workflows": []})
                    if aid not in matrix["plugins"][pid]["agents"]:
                        matrix["plugins"][pid]["agents"].append(aid)

        from routers.workflows import workflow_engine
        if hasattr(workflow_engine, "list_workflows"):
            workflows = workflow_engine.list_workflows()
            for w in workflows:
                wid = getattr(w, "id", None) or (w.get("id") if isinstance(w, dict) else None)
                if wid and wid not in matrix["workflows"]:
                    matrix["workflows"][wid] = {"agents": [], "skills": [], "plugins": []}
    except Exception:
        pass

    return matrix


def _save_interconnections_matrix(matrix: dict) -> None:
    import json
    path = _get_interconnections_path()
    temp = path.with_suffix(".tmp")
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(matrix, f, indent=2)
        temp.replace(path)
    except Exception as e:
        logging.getLogger(__name__).warning("Could not persist interconnections: %s", e)


def _toggle_interconnection(source_type: str, source_id: str, target_type: str, target_id: str, enabled: bool) -> dict:
    matrix = _load_interconnections_matrix()
    plural_map = {
        "plugin": "plugins", "plugins": "plugins",
        "app": "apps", "apps": "apps",
        "agent": "agents", "agents": "agents",
        "skill": "skills", "skills": "skills",
        "workflow": "workflows", "workflows": "workflows"
    }
    s_cat = plural_map.get(source_type.lower())
    t_cat = plural_map.get(target_type.lower())
    if not s_cat or not t_cat:
        raise HTTPException(status_code=400, detail=f"Invalid categories: {source_type}, {target_type}")

    # Forward
    matrix.setdefault(s_cat, {}).setdefault(source_id, {})
    matrix[s_cat][source_id].setdefault(t_cat, [])
    if enabled:
        if target_id not in matrix[s_cat][source_id][t_cat]:
            matrix[s_cat][source_id][t_cat].append(target_id)
    else:
        if target_id in matrix[s_cat][source_id][t_cat]:
            matrix[s_cat][source_id][t_cat].remove(target_id)

    # Reverse
    matrix.setdefault(t_cat, {}).setdefault(target_id, {})
    matrix[t_cat][target_id].setdefault(s_cat, [])
    if enabled:
        if source_id not in matrix[t_cat][target_id][s_cat]:
            matrix[t_cat][target_id][s_cat].append(source_id)
    else:
        if source_id in matrix[t_cat][target_id][s_cat]:
            matrix[t_cat][target_id][s_cat].remove(source_id)

    # -------------------------------------------------------------
    # Dynamic Manifest Synchronization (perfient.yaml, permissions.yaml, agent.yaml)
    # -------------------------------------------------------------
    app_id = source_id if s_cat == "apps" else (target_id if t_cat == "apps" else None)
    plugin_id = source_id if s_cat == "plugins" else (target_id if t_cat == "plugins" else None)
    agent_id = source_id if s_cat == "agents" else (target_id if t_cat == "agents" else None)
    skill_id = source_id if s_cat == "skills" else (target_id if t_cat == "skills" else None)
    workflow_id = source_id if s_cat == "workflows" else (target_id if t_cat == "workflows" else None)

    # Agent -> parent app mapping
    agent_to_parent_app = {
        "support-specialist": "customer-support",
        "customer-support-specialist": "customer-support",
        "business-analyst": "chat",
        "chat-assistant": "chat",
        "coding": "code",
        "comms-specialist": "communication-hub",
        "document-curator": "files",
        "creative-producer": "media",
        "visual-cataloger": "photos",
    }
    if agent_id and not app_id:
        parent = agent_to_parent_app.get(agent_id)
        if parent:
            app_id = parent

    p_caps = DEFAULT_PLUGIN_CAPABILITIES.get(plugin_id, [plugin_id]) if plugin_id else []

    def _resolve_app_dirs(aid: str) -> list:
        cand_list = []
        try:
            from core.apps.manager import app_manager
            a_obj = app_manager.get_app(aid)
            if a_obj and getattr(a_obj, "path", None):
                cand_list.append(Path(a_obj.path))
            if hasattr(app_manager, "apps_dir"):
                cand_list.append(app_manager.apps_dir / aid)
        except Exception:
            pass

        base_search_paths = [
            Path(getattr(server, "APP_MANIFEST_DIR", "/opt/perfient/data/apps")),
            Path(getattr(server, "EXTENSION_DATA_DIR", "/opt/perfient/data")),
            Path(getattr(server, "EXTENSION_DATA_DIR", "/opt/perfient/data")) / "apps",
            Path("/opt/perfient/data/apps"),
            Path(getattr(server, "DATA_DIR", "/data")) / "apps",
            Path("/app-apps"),
            Path("/app-apps/apps"),
            Path("/data/apps"),
            Path(__file__).resolve().parent.parent.parent / "data" / "apps",
            Path(__file__).resolve().parent.parent / "data" / "apps",
        ]

        ids_to_check = [aid]
        if "-" in aid:
            ids_to_check.append(aid.replace("-", "_"))
        if "_" in aid:
            ids_to_check.append(aid.replace("_", "-"))

        for b in base_search_paths:
            for tid in ids_to_check:
                cand_list.append(b / tid)

        seen_dirs = set()
        resolved_dirs = []
        for c in cand_list:
            try:
                res = c.resolve()
                if res.is_dir() and str(res) not in seen_dirs:
                    seen_dirs.add(str(res))
                    resolved_dirs.append(res)
            except Exception:
                pass
        return resolved_dirs

    target_app_dirs = _resolve_app_dirs(app_id) if app_id else []

    # 1. Sync App Manifests (perfient.yaml/yml & permissions.yaml/yml)
    if server.yaml is not None and app_id:
        for ad in target_app_dirs:
            # Sync permissions.yaml / permissions.yml
            for p_name in ("permissions.yaml", "permissions.yml"):
                p_file = ad / p_name
                if p_file.is_file():
                    try:
                        pdata = server.yaml.safe_load(p_file.read_text(encoding="utf-8")) or {}
                        allowed_plugins = pdata.setdefault("allowed_plugins", [])
                        ptools = pdata.setdefault("tools", [])
                        if plugin_id:
                            if enabled:
                                if plugin_id not in allowed_plugins:
                                    allowed_plugins.append(plugin_id)
                                for c in p_caps:
                                    if c not in ptools:
                                        ptools.append(c)
                                if any(k in plugin_id for k in ("imap", "smtp", "email", "mail")):
                                    net = pdata.setdefault("network", {})
                                    net["outbound"] = True
                                    hosts = net.setdefault("allowed_hosts", [])
                                    for h in ["localhost", "127.0.0.1", "postfix", "mail.perfient.local", "smtp.gmail.com", "imap.gmail.com", "outlook.office365.com"]:
                                        if h not in hosts:
                                            hosts.append(h)
                            else:
                                if plugin_id in allowed_plugins:
                                    allowed_plugins.remove(plugin_id)
                                for c in p_caps:
                                    if c in ptools:
                                        ptools.remove(c)
                        if skill_id:
                            if enabled and skill_id not in ptools:
                                ptools.append(skill_id)
                            elif not enabled and skill_id in ptools:
                                ptools.remove(skill_id)
                        p_file.write_text(server.yaml.safe_dump(pdata, allow_unicode=True, sort_keys=False), encoding="utf-8")
                    except Exception as exc:
                        logging.getLogger(__name__).warning("Could not sync permissions for %s: %s", ad, exc)

            # Sync perfient.yaml / perfient.yml
            perf_files = [ad / f for f in ("perfient.yaml", "perfient.yml") if (ad / f).is_file()]
            if not perf_files and (ad / "permissions.yaml").is_file():
                perf_files = [ad / "perfient.yaml"]

            for m_file in perf_files:
                if m_file.is_file():
                    try:
                        mdata = server.yaml.safe_load(m_file.read_text(encoding="utf-8")) or {}
                        if plugin_id:
                            for key in ("allowed_plugins", "plugins"):
                                p_list = mdata.setdefault(key, [])
                                if enabled and plugin_id not in p_list:
                                    p_list.append(plugin_id)
                                elif not enabled and plugin_id in p_list:
                                    p_list.remove(plugin_id)
                        if agent_id:
                            ag_list = mdata.setdefault("agents", [])
                            if enabled and agent_id not in ag_list:
                                ag_list.append(agent_id)
                            elif not enabled and agent_id in ag_list:
                                ag_list.remove(agent_id)
                        if skill_id:
                            sk_list = mdata.setdefault("skills", [])
                            if enabled and skill_id not in sk_list:
                                sk_list.append(skill_id)
                            elif not enabled and skill_id in sk_list:
                                sk_list.remove(skill_id)
                        if workflow_id:
                            wf_list = mdata.setdefault("workflows", [])
                            if enabled and workflow_id not in wf_list:
                                wf_list.append(workflow_id)
                            elif not enabled and workflow_id in wf_list:
                                wf_list.remove(workflow_id)
                        m_file.write_text(server.yaml.safe_dump(mdata, allow_unicode=True, sort_keys=False), encoding="utf-8")
                    except Exception as exc:
                        logging.getLogger(__name__).warning("Could not sync perfient.yaml for %s: %s", ad, exc)

    # 2. Sync Agent Manifests (agent.yaml/yml & in-memory server.AGENTS)
    candidate_agent_yamls = []
    target_agents = [agent_id] if agent_id else []

    for ad in target_app_dirs:
        ag_root = ad / "agents"
        if ag_root.is_dir():
            for ag_dir in ag_root.iterdir():
                if ag_dir.is_dir():
                    if not target_agents or ag_dir.name in target_agents:
                        for ext in (".yaml", ".yml"):
                            ay = ag_dir / f"agent{ext}"
                            if ay.is_file() and ay not in candidate_agent_yamls:
                                candidate_agent_yamls.append(ay)

    if hasattr(server, "AGENTS_DIR") and Path(server.AGENTS_DIR).is_dir():
        for aid in (target_agents or ["support-specialist", "business-analyst", "coding", "comms-specialist"]):
            for ext in (".yaml", ".yml"):
                ay = Path(server.AGENTS_DIR) / aid / f"agent{ext}"
                if ay.is_file() and ay not in candidate_agent_yamls:
                    candidate_agent_yamls.append(ay)

    if server.yaml is not None:
        for ay in candidate_agent_yamls:
            if ay.is_file():
                try:
                    adata = server.yaml.safe_load(ay.read_text(encoding="utf-8")) or {}
                    atools = adata.setdefault("tools", [])
                    askills = adata.setdefault("skills", [])
                    aid = adata.get("id", ay.parent.name)
                    if plugin_id:
                        for c in p_caps + [plugin_id]:
                            if enabled and c not in atools:
                                atools.append(c)
                            elif not enabled and c in atools:
                                atools.remove(c)
                    if skill_id:
                        if enabled and skill_id not in askills:
                            askills.append(skill_id)
                        elif not enabled and skill_id in askills:
                            askills.remove(skill_id)
                    ay.write_text(server.yaml.safe_dump(adata, allow_unicode=True, sort_keys=False), encoding="utf-8")
                    if hasattr(server, "AGENTS") and aid in server.AGENTS:
                        server.AGENTS[aid]["tools"] = list(atools)
                        server.AGENTS[aid]["skills"] = list(askills)
                except Exception as exc:
                    logging.getLogger(__name__).warning("Could not sync agent yaml %s: %s", ay, exc)

    if hasattr(server, "load_agents"):
        try:
            server.AGENTS = server.load_agents()
        except Exception:
            pass

    _save_interconnections_matrix(matrix)
    return matrix


@router.get("/api/extensions/interconnections")
def get_interconnections():
    """Retrieve the full cross-functional interconnection mesh and available entities."""
    matrix = _load_interconnections_matrix()
    exts = list_extensions()
    plugins = exts.get("plugins", [])
    for p in plugins:
        pid = p.get("id")
        if not p.get("capabilities"):
            p["capabilities"] = DEFAULT_PLUGIN_CAPABILITIES.get(pid, ["execute", "status"])

    apps = exts.get("apps", [])
    agents = server.load_agents() if hasattr(server, "load_agents") else {}
    from routers.workflows import workflow_engine
    workflows = workflow_engine.list_workflows() if hasattr(workflow_engine, "list_workflows") else []

    all_apps = [{"id": a.get("id"), "name": a.get("name"), "category": a.get("category", "App"), "icon": a.get("icon", "📦")} for a in apps]
    all_agents = [{"id": aid, "name": ag.get("name"), "icon": ag.get("icon", "🤖"), "description": ag.get("description", "")} for aid, ag in agents.items()]
    all_skills = []
    for aid, ag in agents.items():
        for s in ag.get("skills", []):
            all_skills.append({
                "id": s.get("name"),
                "name": s.get("title", s.get("name")),
                "description": s.get("description", ""),
                "agent_id": aid,
                "agent_name": ag.get("name", aid)
            })
    all_workflows = []
    for w in workflows:
        wid = getattr(w, "id", None) or (w.get("id") if isinstance(w, dict) else "")
        wname = getattr(w, "name", None) or (w.get("name") if isinstance(w, dict) else "Workflow")
        wdesc = getattr(w, "description", None) or (w.get("description") if isinstance(w, dict) else "")
        all_workflows.append({"id": wid, "name": wname, "description": wdesc})

    all_plugins = [{"id": p.get("id"), "name": p.get("name"), "type": p.get("type", "service"), "description": p.get("description", ""), "source_app_id": p.get("source_app_id", ""), "source_app_name": p.get("source_app_name", ""), "capabilities": p.get("capabilities", []), "connected": p.get("connected", True)} for p in plugins]

    # Available tools list for agents (combining built-in tools + plugins + skills)
    core_tools = [
        {"id": "web_search", "name": "Web Search (SearXNG)", "category": "Core Tool"},
        {"id": "python_code_interpreter", "name": "Python Code Interpreter", "category": "Core Tool"},
        {"id": "bash", "name": "Terminal / Bash Command Execution", "category": "Core Tool"},
        {"id": "file_storage", "name": "File Storage (Read/Write)", "category": "Core Tool"},
        {"id": "memory", "name": "Long-Term Conversation Memory", "category": "Core Tool"},
        {"id": "knowledge_base", "name": "Vector Knowledge Base Retrieval", "category": "Core Tool"},
        # Document tools
        {"id": "search_documents", "name": "Search Indexed Documents", "category": "Document Tools"},
        {"id": "read_document", "name": "Read Document Content", "category": "Document Tools"},
        {"id": "list_documents", "name": "List Indexed Documents", "category": "Document Tools"},
        {"id": "index_documents", "name": "Index Document Repository", "category": "Document Tools"},
        # Filesystem tools
        {"id": "list_files", "name": "List Directory Files", "category": "Filesystem"},
        {"id": "search_files", "name": "Search Files", "category": "Filesystem"},
        {"id": "read_file", "name": "Read File Content", "category": "Filesystem"},
        {"id": "file_info", "name": "File Metadata Info", "category": "Filesystem"},
        {"id": "count_image_files", "name": "Count Image Files", "category": "Filesystem"},
        # Communication Hub / Multi-Account Email & WhatsApp tools
        {"id": "list_email_accounts", "name": "List Email Accounts", "category": "Communication"},
        {"id": "sync_inbox", "name": "Sync IMAP Inbox", "category": "Communication"},
        {"id": "read_inbox_emails", "name": "Read Inbox Emails", "category": "Communication"},
        {"id": "get_inbox_email", "name": "Get Inbox Email Content", "category": "Communication"},
        {"id": "send_email", "name": "Send / Queue Outbound Email", "category": "Communication"},
        {"id": "list_email_messages", "name": "List Sent / Queued Emails", "category": "Communication"},
        {"id": "list_whatsapp_accounts", "name": "List WhatsApp Accounts", "category": "Communication"},
        {"id": "send_whatsapp", "name": "Send / Queue WhatsApp Message", "category": "Communication"},
        {"id": "read_whatsapp_messages", "name": "Read WhatsApp Messages", "category": "Communication"},
        {"id": "sync_whatsapp", "name": "Sync WhatsApp Messages", "category": "Communication"},
    ]
    for p in all_plugins:
        core_tools.append({
            "id": p["id"],
            "name": f"Plugin: {p['name']} ({p['id']})",
            "category": "Plugins"
        })
        for cap in p.get("capabilities", []):
            cap_id = cap.get("action") if isinstance(cap, dict) else str(cap)
            cap_desc = cap.get("description") if isinstance(cap, dict) else cap_id
            if cap_id and not any(t["id"] == cap_id for t in core_tools):
                core_tools.append({
                    "id": cap_id,
                    "name": f"{p['name']}: {cap_desc} ({cap_id})",
                    "category": f"Plugin: {p['name']}"
                })
    for s in all_skills:
        core_tools.append({
            "id": s["id"],
            "name": f"Skill: {s['name']} ({s['id']})",
            "category": "Skills"
        })

    return {
        "ok": True,
        "connections": matrix,
        "matrix": matrix,
        "entities": {
            "apps": all_apps,
            "agents": all_agents,
            "skills": all_skills,
            "workflows": all_workflows,
            "plugins": all_plugins,
            "tools": core_tools,
        }
    }


@router.post("/api/extensions/interconnections/toggle")
def toggle_interconnection(req: InterconnectionToggleRequest):
    """Toggle a bidirectional interconnection between apps, agents, skills, plugins, or workflows."""
    matrix = _toggle_interconnection(
        source_type=req.source_type,
        source_id=req.source_id,
        target_type=req.target_type,
        target_id=req.target_id,
        enabled=req.enabled
    )
    return {"ok": True, "connections": matrix, "matrix": matrix}


_SEARXNG_PLACEHOLDER_SECRETS = {
    "",
    "replace-this-with-searxng_secret",
    "ultrasecretkey",
}


class SearxngSecretRequest(BaseModel):
    secret: str = ""
    regenerate: bool = False


def _searxng_settings_path() -> Path:
    return Path(getattr(server, "PLUGIN_MANIFEST_DIR", PLUGIN_MANIFEST_DIR)) / "searxng" / "settings.yml"


def _mask_secret_value(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "****"
    return f"{val[:4]}****{val[-4:]}"


def _read_searxng_secret() -> tuple[str, str]:
    """Return `(secret, source)` from SearXNG `settings.yml` or `SEARXNG_SECRET` env."""
    settings_path = _searxng_settings_path()
    if settings_path.is_file():
        try:
            doc = yaml.safe_load(settings_path.read_text(encoding="utf-8")) or {}
            if isinstance(doc, dict):
                server_cfg = doc.get("server") or {}
                if isinstance(server_cfg, dict):
                    val = str(server_cfg.get("secret_key") or "").strip()
                    if val and val.lower() not in _SEARXNG_PLACEHOLDER_SECRETS:
                        return val, "settings.yml"
        except Exception:
            pass
    env_val = os.environ.get("SEARXNG_SECRET", "").strip()
    if env_val and env_val.lower() not in _SEARXNG_PLACEHOLDER_SECRETS:
        return env_val, "env"
    return "", "unconfigured"


def _update_dotenv_searxng_secret(new_secret: str) -> None:
    """Persist SEARXNG_SECRET into writable container `/app-config/.env` if present."""
    manifest_dir = str(getattr(server, "PLUGIN_MANIFEST_DIR", PLUGIN_MANIFEST_DIR))
    if not manifest_dir.startswith("/opt/perfient"):
        return
    env_path = Path("/app-config/.env")
    if not env_path.is_file():
        return
    try:
        raw_lines = env_path.read_text(encoding="utf-8").splitlines()
        out_lines: list[str] = []
        replaced = False
        for line in raw_lines:
            if "=" in line and not line.lstrip().startswith("#") and line.split("=", 1)[0].strip() == "SEARXNG_SECRET":
                if not replaced:
                    out_lines.append(f"SEARXNG_SECRET={new_secret}")
                    replaced = True
                continue
            out_lines.append(line)
        if not replaced:
            out_lines.append(f"SEARXNG_SECRET={new_secret}")
        env_path.write_text("\n".join(out_lines).rstrip() + "\n", encoding="utf-8")
    except OSError:
        pass


def _write_searxng_secret(new_secret: str) -> bool:
    """Persist secret to `settings.yml`, env, and restart running SearXNG container if available."""
    settings_path = _searxng_settings_path()
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    doc: dict[str, Any] = {}
    if settings_path.is_file():
        try:
            loaded = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                doc = loaded
        except Exception:
            doc = {}
    server_cfg = doc.get("server")
    if not isinstance(server_cfg, dict):
        server_cfg = {}
    server_cfg["secret_key"] = new_secret
    doc["server"] = server_cfg

    temp_path = settings_path.with_suffix(".yml.tmp")
    temp_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    os.replace(temp_path, settings_path)

    os.environ["SEARXNG_SECRET"] = new_secret
    _update_dotenv_searxng_secret(new_secret)

    restarted = False
    client = None
    try:
        import docker  # type: ignore

        client = docker.from_env(timeout=3)
        container_name = getattr(server, "SEARXNG_CONTAINER_NAME", "perfient_searxng")
        container = client.containers.get(container_name)
        if str(getattr(container, "status", "")).lower() == "running":
            container.restart(timeout=5)
            restarted = True
    except Exception:
        restarted = False
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
    return restarted


@router.get("/api/extensions/plugins/searxng/secret")
def get_searxng_secret(request: Request):
    """Return the configured SearXNG session secret for App Hub admin inspection."""
    server._require_app_hub_session(request)
    raw_secret, source = _read_searxng_secret()
    return {
        "configured": bool(raw_secret),
        "secret": raw_secret,
        "masked": _mask_secret_value(raw_secret),
        "source": source,
    }


@router.post("/api/extensions/plugins/searxng/secret")
def update_searxng_secret(request: Request, payload: SearxngSecretRequest):
    """Save or regenerate `SEARXNG_SECRET` inside `data/plugins/searxng/settings.yml`."""
    server._require_app_hub_session(request)
    if payload.regenerate:
        new_secret = secrets.token_urlsafe(48)
    else:
        new_secret = (payload.secret or "").strip()
        if "\r" in new_secret or "\n" in new_secret or not (16 <= len(new_secret) <= 256):
            raise HTTPException(
                status_code=400,
                detail="SEARXNG_SECRET must be 16-256 characters with no line breaks.",
            )
    restarted = _write_searxng_secret(new_secret)
    return {
        "ok": True,
        "configured": True,
        "secret": new_secret,
        "masked": _mask_secret_value(new_secret),
        "source": "settings.yml",
        "restarted": restarted,
    }


@router.get("/api/extensions/plugins/{plugin_id}/details")
def get_plugin_details(plugin_id: str):
    """Return comprehensive description, cross-functional integration guide, and code snippets for a plugin."""
    import json
    exts = list_extensions()
    plugins = exts.get("plugins", [])
    p = next((x for x in plugins if str(x.get("id")) == plugin_id), None)
    if not p:
        raise HTTPException(status_code=404, detail=f"Plugin '{plugin_id}' not found.")

    p_type = p.get("type", "service")
    p_name = p.get("name", plugin_id)
    p_desc = p.get("description", "")
    raw_caps = p.get("capabilities") or DEFAULT_PLUGIN_CAPABILITIES.get(plugin_id, ["execute", "status"])
    caps = [c.get("action") if isinstance(c, dict) else str(c) for c in raw_caps] if isinstance(raw_caps, list) else ["execute", "status"]
    p["capabilities"] = caps

    matrix = _load_interconnections_matrix()
    p_conn = matrix.get("plugins", {}).get(plugin_id, {"apps": [], "agents": [], "skills": [], "workflows": []})

    apps = exts.get("apps", [])
    agents = server.load_agents() if hasattr(server, "load_agents") else {}
    from routers.workflows import workflow_engine
    workflows = workflow_engine.list_workflows() if hasattr(workflow_engine, "list_workflows") else []

    all_apps = [{"id": a.get("id"), "name": a.get("name"), "category": a.get("category", "App")} for a in apps]
    all_agents = [{"id": aid, "name": ag.get("name"), "icon": ag.get("icon", "🤖")} for aid, ag in agents.items()]
    all_skills = []
    for aid, ag in agents.items():
        for s in ag.get("skills", []):
            all_skills.append({"id": s.get("name"), "name": s.get("title", s.get("name")), "agent_id": aid})
    all_workflows = []
    for w in workflows:
        wid = getattr(w, "id", None) or (w.get("id") if isinstance(w, dict) else "")
        wname = getattr(w, "name", None) or (w.get("name") if isinstance(w, dict) else "Workflow")
        all_workflows.append({"id": wid, "name": wname})

    src_app_id = p.get("source_app_id", "")
    src_app_name = p.get("source_app_name") or src_app_id or "Core Platform"

    app_guide = f"Applications connect to {p_name} across the PerfientOS network using the Perfient Core SDK (`sdk.plugins.execute`) or internal REST endpoint `/api/plugins/{plugin_id}/action`. In your app's `permissions.yaml`, add `{plugin_id}` under `allowed_plugins` to receive scoped authentication tokens automatically."
    agent_guide = f"LLM Agents utilize {p_name} as an autonomous tool during conversation. When connected, the tool definition `{plugin_id}` is injected into the agent's active system prompt. The model calls action `{caps[0] if caps else 'execute'}` with structured input parameters."
    skill_guide = f"Automated Workflows and Skills can chain {p_name} into multi-step pipelines as a `tool` step (`type: tool`, `plugin: '{plugin_id}'`). Outputs from this plugin are passed directly into subsequent analysis, model synthesis, or human review checkpoints."

    response_payload: dict[str, Any] = {
        "plugin": p,
        "connections": p_conn,
        "available_entities": {
            "apps": all_apps,
            "agents": all_agents,
            "skills": all_skills,
            "workflows": all_workflows,
        },
        "integration_guide": {
            "overview": p_desc or f"Cross-functional {p_type} plugin for PerfientOS.",
            "source_app_info": f"Originates from {src_app_name} and is designed to operate cross-functionally across all apps, agents, and workflows.",
            "app_integration": app_guide,
            "agent_integration": agent_guide,
            "skill_and_workflow_integration": skill_guide,
            "code_examples": {
                "python": f"""# Python App SDK Integration for {p_name}
from core.sdk import get_sdk

sdk = get_sdk("your-app-id")

# Execute {p_name} action
response = await sdk.plugins.execute(
    plugin_id="{plugin_id}",
    action="{caps[0] if caps else 'execute'}",
    parameters={{
        "payload": "example_input",
        "options": {{"timeout": 30}}
    }}
)
print("Result from {plugin_id}:", response)""",
                "agent_tool": f"""// Agent Tool Schema for {p_name}
{{
  "name": "{plugin_id}",
  "description": "{p_desc[:120]}",
  "parameters": {{
    "type": "object",
    "properties": {{
      "action": {{ "type": "string", "enum": {json.dumps(caps)} }},
      "parameters": {{ "type": "object", "description": "Action input arguments" }}
    }},
    "required": ["action"]
  }}
}}""",
                "workflow_step": f"""# Workflow Pipeline Step
- id: step_{plugin_id.replace('-', '_')}
  name: Execute {p_name}
  type: tool
  config:
    plugin: "{plugin_id}"
    action: "{caps[0] if caps else 'execute'}"
    inputs:
      data: "${{steps.previous_step.output}}"
  next_step: next_checkpoint""",
                "curl": f"""curl -X POST http://localhost:5001/api/plugins/{plugin_id}/action \
  -H "Content-Type: application/json" \
  -d '{{"action": "{caps[0] if caps else 'execute'}", "parameters": {{"sample": true}}}}'"""
            }
        },
        "code_snippets": {
            "python": f"""# Python App SDK Integration for {p_name}
from core.sdk import get_sdk

sdk = get_sdk("your-app-id")

# Execute {p_name} action
response = await sdk.plugins.execute(
    plugin_id="{plugin_id}",
    action="{caps[0] if caps else 'execute'}",
    parameters={{
        "payload": "example_input",
        "options": {{"timeout": 30}}
    }}
)
print("Result from {plugin_id}:", response)""",
            "agent_tool": f"""// Agent Tool Schema for {p_name}
{{
  "name": "{plugin_id}",
  "description": "{p_desc[:120]}",
  "parameters": {{
    "type": "object",
    "properties": {{
      "action": {{ "type": "string", "enum": {json.dumps(caps)} }},
      "parameters": {{ "type": "object", "description": "Action input arguments" }}
    }},
    "required": ["action"]
  }}
}}""",
            "workflow_step": f"""# Workflow Pipeline Step
- id: step_{plugin_id.replace('-', '_')}
  name: Execute {p_name}
  type: tool
  config:
    plugin: "{plugin_id}"
    action: "{caps[0] if caps else 'execute'}"
    inputs:
      data: "${{steps.previous_step.output}}"
  next_step: next_checkpoint""",
            "curl": f"""curl -X POST http://localhost:5001/api/plugins/{plugin_id}/action \
  -H "Content-Type: application/json" \
  -d '{{"action": "{caps[0] if caps else 'execute'}", "parameters": {{"sample": true}}}}'"""
        },
        "capabilities": caps
    }
    if plugin_id == "searxng":
        raw_secret, secret_source = _read_searxng_secret()
        response_payload["service_config"] = {
            "secret_managed": True,
            "secret_env_key": "SEARXNG_SECRET",
            "secret_configured": bool(raw_secret),
            "secret_masked": _mask_secret_value(raw_secret),
            "secret_source": secret_source,
            "settings_file": "data/plugins/searxng/settings.yml",
        }
    return response_payload



@router.patch("/api/extensions/{kind}/{item_id}/state")
@router.post("/api/extensions/{kind}/{item_id}/state")
def set_extension_state(kind: str, item_id: str, request: Request, payload: ExtensionActionRequest):
    return server.set_extension_state(kind, item_id, request, payload)


@router.delete("/api/extensions/plugins/{plugin_id}/connect")
@router.post("/api/extensions/plugins/{plugin_id}/disconnect")
def disconnect_plugin(plugin_id: str, request: Request):
    return server.disconnect_plugin(plugin_id, request)


@router.post("/api/extensions/plugins/{plugin_id}/connect")
def connect_plugin(plugin_id: str, request: Request, payload: ExtensionActionRequest | None = None):
    if payload is None:
        payload = ExtensionActionRequest(values={})
    manifest_path = Path(server.PLUGIN_MANIFEST_DIR) / f"{plugin_id}.yaml"
    if manifest_path.is_file():
        return server.connect_plugin(plugin_id, request, payload)
    server._require_app_hub_session(request)
    server._save_plugin_connected_state(plugin_id, True)
    return {"ok": True, "connected": True, "bundled": True}


async def _read_json_or_form(request: Request) -> tuple[dict, Any]:
    """Parse either application/json or multipart/form-data payload."""
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        body = await request.json()
        return (body if isinstance(body, dict) else {}), None
    form = await request.form()
    data: dict = {}
    upload = None
    for k, v in form.multi_items():
        if hasattr(v, "read") and hasattr(v, "filename"):
            upload = v
        else:
            data[k] = v
    return data, upload


@router.post("/api/extensions/import/skill")
async def import_open_standard_skill(request: Request):
    """Import a skill from standard SKILL.md text/file, .zip archive, or GitHub URL."""
    server._require_app_hub_session(request)
    from core.extensions_importer import import_standard_skill

    data, upload = await _read_json_or_form(request)
    raw_text = str(data.get("raw_text") or "")
    zip_bytes = None
    filename = str(data.get("filename") or "SKILL.md")
    if upload is not None:
        filename = upload.filename or filename
        content = await upload.read()
        if filename.lower().endswith(".zip"):
            zip_bytes = content
        else:
            raw_text = content.decode("utf-8", errors="replace")

    try:
        return import_standard_skill(
            raw_text=raw_text,
            zip_bytes=zip_bytes,
            repo_url=str(data.get("repo_url") or ""),
            agent_id=str(data.get("agent_id") or "general"),
            filename=filename,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/extensions/import/plugin")
async def import_open_standard_plugin(request: Request):
    """Import a plugin from MCP Server URL, mcp.json, or OpenAPI JSON/YAML."""
    server._require_app_hub_session(request)
    from core.extensions_importer import import_standard_plugin

    data, upload = await _read_json_or_form(request)
    openapi_spec = str(data.get("openapi_spec") or "")
    mcp_json = str(data.get("mcp_json") or "")
    if upload is not None:
        raw_up = (await upload.read()).decode("utf-8", errors="replace")
        if "mcpServers" in raw_up:
            mcp_json = raw_up
        else:
            openapi_spec = raw_up

    raw_agents = data.get("agent_ids")
    if isinstance(raw_agents, str):
        agent_ids = [a.strip() for a in raw_agents.split(",") if a.strip()]
    elif isinstance(raw_agents, list):
        agent_ids = [str(a).strip() for a in raw_agents if str(a).strip()]
    else:
        agent_ids = ["general"]

    raw_outbound = data.get("allow_outbound", True)
    allow_outbound = raw_outbound if isinstance(raw_outbound, bool) else str(raw_outbound).lower() not in {"false", "0", "no"}

    try:
        return import_standard_plugin(
            mcp_url=str(data.get("mcp_url") or ""),
            mcp_json=mcp_json,
            openapi_spec=openapi_spec,
            name=str(data.get("name") or ""),
            plugin_id=str(data.get("id") or data.get("plugin_id") or ""),
            description=str(data.get("description") or ""),
            agent_ids=agent_ids,
            allow_outbound=allow_outbound,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/extensions/import/agent")
async def import_open_standard_agent(request: Request):
    """Import an agent from AGENT.md/YAML or open form + external HTTP endpoint + RBAC."""
    server._require_app_hub_session(request)
    from core.extensions_importer import import_standard_agent

    data, upload = await _read_json_or_form(request)
    raw_text = str(data.get("raw_text") or "")
    if upload is not None:
        raw_text = (await upload.read()).decode("utf-8", errors="replace")

    def _split_list(val):
        if val is None:
            return None
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
        return [x.strip() for x in str(val).split(",") if x.strip()]

    try:
        return import_standard_agent(
            raw_text=raw_text,
            name=str(data.get("name") or ""),
            agent_id=str(data.get("id") or data.get("agent_id") or ""),
            description=str(data.get("description") or ""),
            instructions=str(data.get("instructions") or ""),
            icon=str(data.get("icon") or "🤖"),
            external_endpoint=str(data.get("external_endpoint") or ""),
            external_api_key=str(data.get("external_api_key") or ""),
            external_model=str(data.get("external_model") or ""),
            tools=_split_list(data.get("tools")),
            skills=_split_list(data.get("skills")),
            access_mode=str(data.get("access_mode") or "all_users"),
            allowed_users=_split_list(data.get("allowed_users")),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
