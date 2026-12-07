"""

App Package Manager for PerfientOS.

Handles package import, unzipping with Zip-Slip protection, security auditing,

discovery of app-bundled agents/skills/workflows/connectors, and lifecycle state.

"""

from __future__ import annotations

import json

import logging

import os

import shutil

import sqlite3

import tempfile

import time

import zipfile

from pathlib import Path

from typing import Any



import yaml



from core.apps.models import (

    AppManifest,

    AppPackageInfo,

    AppPermissions,

    SecurityScanReport,

    SecurityStatus,

)

from core.apps.scanner import AppSecurityScanner

from core.database import connect_chat_db



logger = logging.getLogger(__name__)



def _resolve_default_apps_dir() -> Path:
    env_dir = os.environ.get('PERFIENT_APPS_DIR')
    if env_dir and Path(env_dir).is_dir():
        return Path(env_dir).resolve()
    docker_apps = Path('/opt/perfient/data/apps')
    if docker_apps.is_dir():
        return docker_apps.resolve()
    repo_apps = Path(__file__).resolve().parent.parent.parent.parent / 'data' / 'apps'
    if repo_apps.is_dir() and (repo_apps / 'packages').is_dir():
        try:
            if repo_apps.resolve() != Path('/data/apps'):
                return repo_apps.resolve()
        except Exception:
            return repo_apps.resolve()
    for candidate in [Path('/app-apps'), Path('/data/apps')]:
        if candidate.is_dir():
            return candidate.resolve()
    return repo_apps.resolve()

# Default base directory for installed apps

DEFAULT_APPS_DIR = _resolve_default_apps_dir()





class AppManager:

    """Manages the lifecycle, security verification, and registration of App Packages."""



    def __init__(self, apps_dir: Path | None = None, packages_dir: Path | None = None):

        self.apps_dir = apps_dir or DEFAULT_APPS_DIR

        self.apps_dir.mkdir(parents=True, exist_ok=True)

        self.packages_dir = packages_dir or (self.apps_dir / "packages")

        self.packages_dir.mkdir(parents=True, exist_ok=True)

        self._mounted_routers = {}

        self._mounted_frontends: dict[str, str] = {}

        self._fastapi_app = None

        self._init_db()



    def _sync_disk_apps(self) -> None:

        """Scan self.apps_dir and ensure every app with a perfient.yaml is registered in DB."""

        if not self.apps_dir.is_dir():

            return



        ignored_dirs = {"packages", "templates", ".sandboxes", "plugins", "__pycache__"}

        disk_app_ids = set()

        newly_registered: list[str] = []



        for item in self.apps_dir.iterdir():

            if not item.is_dir() or item.name in ignored_dirs or item.name.startswith((".", "_")):

                continue



            manifest_file = item / "perfient.yaml"

            if not manifest_file.is_file():

                continue



            try:

                manifest_dict = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}

                app_id = manifest_dict.get("id") or item.name

                disk_app_ids.add(app_id)



                with connect_chat_db() as conn:

                    cursor = conn.cursor()

                    cursor.execute("SELECT id FROM installed_apps WHERE id = ?", (app_id,))

                    existing = cursor.fetchone()



                if not existing:

                    scan_report = AppSecurityScanner.scan_package(item)

                    permissions_file = item / "permissions.yaml"

                    perm_data = yaml.safe_load(permissions_file.read_text(encoding="utf-8")) if permissions_file.is_file() else {}

                    permissions = AppPermissions.model_validate(perm_data or {})

                    manifest = AppManifest.model_validate(manifest_dict)



                    with connect_chat_db() as conn:

                        conn.execute(

                            """

                            INSERT OR REPLACE INTO installed_apps 

                            (id, name, version, enabled, manifest_json, permissions_json, scan_report_json, installed_at)

                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)

                            """,

                            (

                                app_id,

                                manifest.name,

                                manifest.version,

                                1,

                                manifest.model_dump_json(),

                                permissions.model_dump_json(),

                                scan_report.model_dump_json(),

                                time.time(),

                            ),

                        )

                    newly_registered.append(app_id)

                    logger.info("Auto-registered app package found on disk: %s", app_id)

            except Exception as exc:

                logger.warning("Could not auto-register disk app %s: %s", item.name, exc)



        # Clean up stale DB records whose directory no longer exists on disk

        try:

            with connect_chat_db() as conn:

                cursor = conn.cursor()

                cursor.execute("SELECT id FROM installed_apps")

                db_ids = [r[0] for r in cursor.fetchall()]

                for db_id in db_ids:

                    if db_id not in disk_app_ids and not (self.apps_dir / db_id).is_dir():

                        conn.execute("DELETE FROM installed_apps WHERE id = ?", (db_id,))

                        logger.info("Removed stale installed_app DB record: %s", db_id)

        except Exception as exc:

            logger.warning("Error cleaning up stale installed_apps DB entries: %s", exc)

        if self._fastapi_app and newly_registered:

            for app_id in newly_registered:

                try:

                    self.mount_app_routes(app_id, self._fastapi_app)

                except Exception as exc:

                    logger.warning("Could not mount newly discovered app %s: %s", app_id, exc)



    def _init_db(self) -> None:

        try:

            with connect_chat_db() as conn:

                conn.execute(

                    """

                    CREATE TABLE IF NOT EXISTS installed_apps (

                        id TEXT PRIMARY KEY,

                        name TEXT NOT NULL,

                        version TEXT NOT NULL,

                        enabled INTEGER NOT NULL DEFAULT 1,

                        manifest_json TEXT NOT NULL,

                        permissions_json TEXT NOT NULL,

                        scan_report_json TEXT NOT NULL,

                        installed_at REAL NOT NULL

                    )

                    """

                )

        except Exception as exc:

            logger.warning("Could not initialize installed_apps table: %s", exc)



    def list_apps(self) -> list[AppPackageInfo]:

        """List all installed apps with live component counts."""

        self._sync_disk_apps()

        apps: list[AppPackageInfo] = []

        try:

            with connect_chat_db() as conn:

                cursor = conn.cursor()

                cursor.execute("SELECT id, enabled, manifest_json, permissions_json, scan_report_json, installed_at FROM installed_apps ORDER BY installed_at DESC")

                rows = cursor.fetchall()



            for row in rows:

                app_id, enabled, m_json, p_json, s_json, installed_at = row

                app_path = self.apps_dir / app_id

                if not app_path.is_dir():

                    continue



                manifest = AppManifest.model_validate_json(m_json)

                permissions = AppPermissions.model_validate_json(p_json)

                security_report = SecurityScanReport.model_validate_json(s_json)



                components = self._discover_components(app_path)



                apps.append(

                    AppPackageInfo(

                        manifest=manifest,

                        permissions=permissions,

                        enabled=bool(enabled),

                        installed_at=installed_at,

                        security_report=security_report,

                        path=str(app_path),

                        agents_count=len(components["agents"]),

                        skills_count=len(components["skills"]),

                        workflows_count=len(components["workflows"]),

                        connectors_count=len(components["connectors"]),

                        agents=components["agents"],

                        skills=components["skills"],

                        workflows=components["workflows"],

                        connectors=components["connectors"],

                    )

                )

        except Exception as exc:

            logger.error("Error listing installed apps: %s", exc)

        return apps



    def get_app(self, app_id: str) -> AppPackageInfo | None:

        all_apps = self.list_apps()

        for app in all_apps:

            if app.manifest.id == app_id:

                return app

        return None



    def get_enabled_app_paths(self) -> list[Path]:

        """Return directories of all currently enabled apps."""

        enabled_paths: list[Path] = []

        try:

            with connect_chat_db() as conn:

                cursor = conn.cursor()

                cursor.execute("SELECT id FROM installed_apps WHERE enabled = 1")

                for row in cursor.fetchall():

                    p = self.apps_dir / row[0]

                    if p.is_dir():

                        enabled_paths.append(p)

        except Exception as exc:

            logger.warning("Could not query enabled app paths: %s", exc)

        return enabled_paths



    def import_package_from_directory(self, source_dir: Path, force: bool = False, override_metadata: dict | None = None) -> AppPackageInfo:

        """Scan, validate, and install an app package from a directory."""

        if not source_dir.is_dir():

            raise ValueError(f"Source directory '{source_dir}' does not exist.")



        manifest_file = source_dir / "perfient.yaml"

        if not manifest_file.is_file():

            raise ValueError("App package missing 'perfient.yaml'")



        manifest_dict = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}
        if override_metadata:
            for k in ["name", "version", "description", "release_notes"]:
                val = override_metadata.get(k)
                if val is not None and str(val).strip():
                    manifest_dict[k] = str(val).strip()
            manifest_file.write_text(yaml.safe_dump(manifest_dict, sort_keys=False), encoding="utf-8")

        manifest = AppManifest.model_validate(manifest_dict)



        # 1. Run Security Hazard Scan

        scan_report = AppSecurityScanner.scan_package(source_dir)

        if not scan_report.passed and not force:

            hazards_desc = "; ".join(f"[{h.severity}] {h.description} in {h.file}" for h in scan_report.hazards)

            raise PermissionError(f"Security hazard scanner rejected app '{manifest.id}': {hazards_desc}")



        permissions_file = source_dir / "permissions.yaml"

        perm_data = yaml.safe_load(permissions_file.read_text(encoding="utf-8")) if permissions_file.is_file() else {}

        permissions = AppPermissions.model_validate(perm_data or {})



        # 2. Copy into destination (safely handle in-place import)

        dest_dir = (self.apps_dir / manifest.id).resolve()

        if source_dir.resolve() != dest_dir:

            if dest_dir.exists():

                shutil.rmtree(dest_dir, ignore_errors=True)

            shutil.copytree(source_dir, dest_dir)



        now = time.time()

        # 3. Save to database

        with connect_chat_db() as conn:

            conn.execute(

                """

                INSERT OR REPLACE INTO installed_apps (id, name, version, enabled, manifest_json, permissions_json, scan_report_json, installed_at)

                VALUES (?, ?, ?, ?, ?, ?, ?, ?)

                """,

                (

                    manifest.id,

                    manifest.name,

                    manifest.version,

                    1,

                    manifest.model_dump_json(),

                    permissions.model_dump_json(),

                    scan_report.model_dump_json(),

                    now,

                ),

            )



        # 4. Trigger hot-reload of platform components

        if manifest.id in self._mounted_routers or manifest.id in self._mounted_frontends:

            self.unmount_app_routes(manifest.id)

            self.mount_app_routes(manifest.id, reload=True)

        self.reload_platform_integrations()
        self.start_app_runtime(manifest.id)
        try:
            from core.watchdog.service import watchdog_service
            from core.watchdog.schemas import EventCategory
            watchdog_service.audit.log(
                category=EventCategory.APP_LIFECYCLE,
                action_attempted=f"Install app package '{manifest.id}'",
                app_id=manifest.id,
                details={"version": manifest.version, "score": scan_report.score},
            )
        except Exception:
            pass



        components = self._discover_components(dest_dir)

        return AppPackageInfo(

            manifest=manifest,

            permissions=permissions,

            enabled=True,

            installed_at=now,

            security_report=scan_report,

            path=str(dest_dir),

            agents_count=len(components["agents"]),

            skills_count=len(components["skills"]),

            workflows_count=len(components["workflows"]),

            connectors_count=len(components["connectors"]),

            agents=components["agents"],

            skills=components["skills"],

            workflows=components["workflows"],

            connectors=components["connectors"],

        )



    def list_uninstalled_packages(self) -> list[dict[str, Any]]:

        """

        List packages in self.packages_dir that are NOT currently installed in self.apps_dir.

        Returns package metadata with is_uninstalled_package=True and installed=False.

        """

        uninstalled: list[dict[str, Any]] = []

        if not self.packages_dir.is_dir():

            return uninstalled



        installed_ids = {

            p.name for p in self.apps_dir.iterdir()

            if p.is_dir() and (p / "perfient.yaml").is_file()

        }



        for zfile in sorted(self.packages_dir.glob("*.zip")):

            try:

                with zipfile.ZipFile(zfile, "r") as zf:

                    yaml_entries = [f for f in zf.namelist() if f == "perfient.yaml" or f.endswith("/perfient.yaml")]

                    if not yaml_entries:

                        continue

                    yaml_entries.sort(key=len)

                    raw_yaml = zf.read(yaml_entries[0]).decode("utf-8")

                    mdata = yaml.safe_load(raw_yaml) or {}

                    app_id = mdata.get("id") or zfile.stem



                    if app_id in installed_ids:

                        continue



                    uninstalled.append({

                        "id": app_id,

                        "name": mdata.get("name", app_id.title()),

                        "description": mdata.get("description", "Ready to install app package."),

                        "version": mdata.get("version", "1.0.0"),
                        "release_notes": mdata.get("release_notes", ""),

                        "author": mdata.get("author", "Perfient"),

                        "category": mdata.get("category", "App"),

                        "icon": mdata.get("icon", "package"),

                        "tags": mdata.get("tags", []),

                        "package_filename": zfile.name,

                        "package_size": zfile.stat().st_size,

                        "installed": False,

                        "enabled": False,

                        "package": True,

                        "is_uninstalled_package": True,

                    })

            except Exception as exc:

                logger.warning("Error reading uninstalled package %s: %s", zfile.name, exc)



        return uninstalled



    def install_package_by_id(self, app_id: str, force: bool = False) -> AppPackageInfo:

        """Install an app from its package zip file in self.packages_dir."""

        target_zip = self.packages_dir / f"{app_id}.zip"

        if not target_zip.is_file():

            found = None

            if self.packages_dir.is_dir():

                for zfile in self.packages_dir.glob("*.zip"):

                    try:

                        with zipfile.ZipFile(zfile, "r") as zf:

                            yaml_entries = [f for f in zf.namelist() if f == "perfient.yaml" or f.endswith("/perfient.yaml")]

                            if yaml_entries:

                                yaml_entries.sort(key=len)

                                raw_yaml = zf.read(yaml_entries[0]).decode("utf-8")

                                mdata = yaml.safe_load(raw_yaml) or {}

                                if mdata.get("id") == app_id:

                                    found = zfile

                                    break

                    except Exception:

                        pass

            if not found:

                raise FileNotFoundError(f"Package for app '{app_id}' not found in {self.packages_dir}.")

            target_zip = found



        return self.import_package_from_zip(target_zip, force=force, archive_copy=False)



    def import_package_from_zip(self, zip_path: Path, force: bool = False, archive_copy: bool = True, override_metadata: dict | None = None) -> AppPackageInfo:

        """Safely extract zip archive with Zip-Slip protection, then scan and install."""

        if not zip_path.is_file():

            raise ValueError(f"Zip archive '{zip_path}' not found.")



        with tempfile.TemporaryDirectory(prefix="perfient_app_import_") as tmpdir:

            tmp_path = Path(tmpdir)

            with zipfile.ZipFile(zip_path, "r") as zf:

                # Zip-Slip protection: ensure no entry extracts outside target directory

                for member in zf.namelist():

                    target = (tmp_path / member).resolve()

                    if not str(target).startswith(str(tmp_path.resolve())):

                        raise PermissionError(f"Malicious zip archive: entry '{member}' attempts path traversal!")

                zf.extractall(tmp_path)



            # Check if extracted files are inside a single root folder

            extracted_items = [p for p in tmp_path.iterdir() if p.name not in {"__MACOSX"}]

            if len(extracted_items) == 1 and extracted_items[0].is_dir() and not (tmp_path / "perfient.yaml").is_file():

                app_root = extracted_items[0]

            else:

                app_root = tmp_path



            result = self.import_package_from_directory(app_root, force=force, override_metadata=override_metadata)



            if archive_copy and self.packages_dir.is_dir():

                try:

                    dest_archive = self.packages_dir / f"{result.manifest.id}.zip"

                    shutil.copy2(zip_path, dest_archive)

                    logger.info("Archived imported package zip to %s", dest_archive)

                except Exception as exc:

                    logger.warning("Could not archive package zip: %s", exc)



            return result



    def _get_app_compose_file(self, app_id: str | Path) -> Path | None:
        """Find the compose file for an app package if defined."""
        app_id_str = app_id.name if isinstance(app_id, Path) else str(app_id)
        app_dir = self.apps_dir / app_id_str
        manifest_file = app_dir / "perfient.yaml"
        if manifest_file.is_file():
            try:
                mdata = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}
                compose_rel = (mdata.get("entrypoints") or {}).get("compose")
                if compose_rel:
                    candidate = app_dir / compose_rel
                    if candidate.is_file():
                        return candidate
            except Exception:
                pass
        for candidate_name in ["docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"]:
            candidate = app_dir / candidate_name
            if candidate.is_file():
                return candidate
        return None

    def start_app_runtime(self, app_id: str | Path) -> bool:
        """Start containerized runtime for an app if docker-compose specification is present."""
        compose_file = self._get_app_compose_file(app_id)
        if not compose_file:
            return False
        app_id_str = app_id.name if isinstance(app_id, Path) else str(app_id)
        logger.info("Starting container runtime for app '%s' from %s", app_id_str, compose_file)
        import subprocess
        try:
            res = subprocess.run(
                ["docker", "compose", "-f", str(compose_file), "up", "-d"],
                cwd=str(compose_file.parent),
                capture_output=True,
                text=True,
                timeout=60,
            )
            if res.returncode == 0:
                logger.info("Successfully started runtime for app '%s'", app_id_str)
                return True
            else:
                logger.warning("Docker compose up for app '%s' exited with code %s: %s", app_id_str, res.returncode, res.stderr)
                return False
        except Exception as exc:
            logger.info("Docker compose runtime not launched for app '%s' (docker may be offline or not installed): %s", app_id_str, exc)
            return False

    def stop_app_runtime(self, app_id: str | Path) -> bool:
        """Stop containerized runtime for an app if docker-compose specification is present."""
        compose_file = self._get_app_compose_file(app_id)
        if not compose_file:
            return False
        app_id_str = app_id.name if isinstance(app_id, Path) else str(app_id)
        logger.info("Stopping container runtime for app '%s' from %s", app_id_str, compose_file)
        import subprocess
        try:
            res = subprocess.run(
                ["docker", "compose", "-f", str(compose_file), "down"],
                cwd=str(compose_file.parent),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if res.returncode == 0:
                logger.info("Successfully stopped runtime for app '%s'", app_id_str)
                return True
            else:
                logger.warning("Docker compose down for app '%s' exited with code %s: %s", app_id_str, res.returncode, res.stderr)
                return False
        except Exception as exc:
            logger.info("Docker compose runtime stop error for app '%s': %s", app_id_str, exc)
            return False

    def enable_app(self, app_id: str) -> bool:

        with connect_chat_db() as conn:

            conn.execute("UPDATE installed_apps SET enabled = 1 WHERE id = ?", (app_id,))
        self.start_app_runtime(app_id)

        self.reload_platform_integrations()

        return True



    def disable_app(self, app_id: str) -> bool:
        self.stop_app_runtime(app_id)

        with connect_chat_db() as conn:

            conn.execute("UPDATE installed_apps SET enabled = 0 WHERE id = ?", (app_id,))

        self.reload_platform_integrations()

        return True



    def uninstall_app(self, app_id: str) -> bool:
        self.stop_app_runtime(app_id)

        target = self.apps_dir / app_id

        if target.is_dir():

            shutil.rmtree(target, ignore_errors=True)



        with connect_chat_db() as conn:

            conn.execute("DELETE FROM installed_apps WHERE id = ?", (app_id,))



        self.reload_platform_integrations()

        return True



    def _discover_components(self, app_path: Path) -> dict[str, list[dict[str, Any]]]:

        """Inspect directory structure and parse bundled agents, skills, workflows, connectors."""

        res: dict[str, list[dict[str, Any]]] = {

            "agents": [],

            "skills": [],

            "workflows": [],

            "connectors": [],

        }



        # 1. Agents in <app>/agents/<agent_name>/agent.yaml

        agents_dir = app_path / "agents"

        if agents_dir.is_dir():

            for child in sorted(agents_dir.iterdir()):

                if child.is_dir():

                    manifest_file = child / "agent.yaml"

                    if manifest_file.is_file():

                        try:

                            adata = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}

                            res["agents"].append({

                                "id": adata.get("id", child.name),

                                "name": adata.get("name", child.name.title()),

                                "description": adata.get("description", ""),

                                "tools": adata.get("tools", []),

                                "skills": adata.get("skills", []),

                            })

                        except Exception:

                            pass



        # 2. Skills in <app>/skills/*.md

        skills_dir = app_path / "skills"

        if skills_dir.is_dir():

            for sfile in sorted(skills_dir.glob("*.md")):

                try:

                    content = sfile.read_text(encoding="utf-8")

                    name = sfile.stem

                    description = ""

                    if content.startswith("---"):

                        parts = content.split("---", 2)

                        if len(parts) >= 3:

                            fm = yaml.safe_load(parts[1]) or {}

                            name = fm.get("name", name)

                            description = fm.get("description", "")

                    res["skills"].append({

                        "id": sfile.stem,

                        "name": name,

                        "description": description,

                    })

                except Exception:

                    pass



        # 3. Workflows in <app>/workflows/*.yaml or *.json

        wf_dir = app_path / "workflows"

        if wf_dir.is_dir():

            for wfile in sorted(wf_dir.iterdir()):

                if wfile.suffix in {".yaml", ".yml", ".json"}:

                    try:

                        content = wfile.read_text(encoding="utf-8")

                        wdata = json.loads(content) if wfile.suffix == ".json" else yaml.safe_load(content)

                        if isinstance(wdata, dict) and "name" in wdata:

                            res["workflows"].append({

                                "id": wdata.get("id", wfile.stem),

                                "name": wdata.get("name", wfile.stem.title()),

                                "description": wdata.get("description", ""),

                                "category": wdata.get("category", "App Workflow"),

                            })

                    except Exception:

                        pass



        # 4. Connectors in <app>/connectors/*.yaml

        conn_dir = app_path / "connectors"

        if conn_dir.is_dir():

            for cfile in sorted(conn_dir.iterdir()):

                if cfile.suffix in {".yaml", ".yml", ".json"}:

                    try:

                        content = cfile.read_text(encoding="utf-8")

                        cdata = json.loads(content) if cfile.suffix == ".json" else yaml.safe_load(content)

                        if isinstance(cdata, dict):
                            entry = dict(cdata)
                            entry.setdefault("id", cfile.stem)
                            entry.setdefault("name", cfile.stem.title())
                            entry.setdefault("type", "api")
                            entry.setdefault("description", "")
                            res["connectors"].append(entry)

                    except Exception:

                        pass



        return res



    def mount_installed_apps(self, fastapi_app: Any = None) -> None:

        """Dynamically load and mount backend routers and frontends for all enabled apps."""

        if fastapi_app:

            self._fastapi_app = fastapi_app

        app = fastapi_app or self._fastapi_app

        if not app:

            return

        self._sync_disk_apps()

        for p in self.get_enabled_app_paths():

            app_id = p.name if isinstance(p, Path) else str(p)

            self.mount_app_routes(app_id, app)



    def _load_manifest_dict(self, app_dir: Path) -> dict[str, Any]:
        manifest_file = app_dir / "perfient.yaml"
        if not manifest_file.is_file():
            return {}
        try:
            data = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _resolve_backend_entrypoint(self, app_dir: Path) -> tuple[Path | None, str]:
        mdata = self._load_manifest_dict(app_dir)
        backend_spec = (mdata.get("entrypoints") or {}).get("backend")
        router_var = "router"
        candidate: Path | None = None
        if isinstance(backend_spec, str) and backend_spec.strip():
            raw = backend_spec.strip()
            if ":" in raw:
                rel_part, var_part = raw.rsplit(":", 1)
                if var_part.strip():
                    router_var = var_part.strip()
            else:
                rel_part = raw
            resolved = (app_dir / rel_part.strip()).resolve()
            try:
                resolved.relative_to(app_dir.resolve())
                if resolved.is_file():
                    candidate = resolved
            except ValueError:
                candidate = None
        if candidate is None:
            default_router = app_dir / "backend" / "router.py"
            if default_router.is_file():
                candidate = default_router
        return candidate, router_var

    def _resolve_frontend_dir(self, app_dir: Path) -> Path | None:
        mdata = self._load_manifest_dict(app_dir)
        frontend_spec = (mdata.get("entrypoints") or {}).get("frontend")
        if isinstance(frontend_spec, str) and frontend_spec.strip():
            resolved = (app_dir / frontend_spec.strip()).resolve()
            try:
                resolved.relative_to(app_dir.resolve())
                target_dir = resolved if resolved.is_dir() else resolved.parent
                if target_dir.is_dir():
                    return target_dir
            except ValueError:
                pass
        default_dir = app_dir / "frontend"
        return default_dir if default_dir.is_dir() else None

    def get_app_module(self, app_id: str | Path, reload: bool = False) -> Any | None:
        """Dynamically load and return the backend module for an installed app."""
        app_id_str = app_id.name if isinstance(app_id, Path) else str(app_id)
        app_dir = self.apps_dir / app_id_str
        router_file, _ = self._resolve_backend_entrypoint(app_dir)
        if not router_file or not router_file.is_file():
            return None
        import importlib.util
        import sys
        mod_name = f"perfient_app_{app_id_str.replace('-', '_')}"
        if reload:
            sys.modules.pop(mod_name, None)
        elif mod_name in sys.modules:
            return sys.modules[mod_name]
        spec = importlib.util.spec_from_file_location(mod_name, router_file)
        if not spec or not spec.loader:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        return mod

    def mount_app_routes(self, app_id: str | Path, fastapi_app: Any = None, reload: bool = False) -> bool:

        """Dynamically load and mount backend/router.py and frontend/ static assets for one app."""

        app_id_str = app_id.name if isinstance(app_id, Path) else str(app_id)

        app = fastapi_app or self._fastapi_app

        if not app:

            try:

                import server

                app = getattr(server, "app", None)

            except Exception:

                app = None

        if not app:

            return False

        app_dir = self.apps_dir / app_id_str
        if not app_dir.is_dir():
            return False

        if reload or app_id_str in self._mounted_routers:
            self.unmount_app_routes(app_id_str, app)

        mounted_any = False

        try:
            _, router_var = self._resolve_backend_entrypoint(app_dir)
            mod = self.get_app_module(app_id_str, reload=reload)
            router = getattr(mod, router_var, None) if mod else None

            if router:
                app.include_router(router)
                self._mounted_routers[app_id_str] = router
                mounted_any = True
                logger.info("Dynamically mounted backend router for app '%s' (%d routes)", app_id_str, len(router.routes))
        except Exception as exc:
            logger.error("Failed to dynamically mount router for app '%s': %s", app_id_str, exc)

        frontend_dir = self._resolve_frontend_dir(app_dir)
        if frontend_dir and hasattr(app, "mount"):
            try:
                from starlette.staticfiles import StaticFiles

                mount_path = f"/apps/{app_id_str}"
                if not any(getattr(r, "path", None) == mount_path for r in getattr(app, "routes", [])):
                    app.mount(mount_path, StaticFiles(directory=str(frontend_dir), html=True), name=f"app_{app_id_str.replace('-', '_')}_static")
                    logger.info("Mounted static frontend assets for app '%s' at %s", app_id_str, mount_path)
                self._mounted_frontends[app_id_str] = mount_path
                mounted_any = True
            except Exception as static_exc:
                logger.debug("Could not mount static frontend for app %s: %s", app_id_str, static_exc)

        return mounted_any



    def unmount_app_routes(self, app_id: str | Path, fastapi_app: Any = None) -> bool:

        """Dynamically remove backend and frontend routes for an uninstalled or disabled app."""

        app_id = app_id.name if isinstance(app_id, Path) else str(app_id)

        app = fastapi_app or self._fastapi_app

        if not app:

            try:

                import server

                app = getattr(server, "app", None)

            except Exception:

                app = None

        if not app or (app_id not in self._mounted_routers and app_id not in self._mounted_frontends):

            return False

        router = self._mounted_routers.pop(app_id, None)
        mount_path = self._mounted_frontends.pop(app_id, f"/apps/{app_id}")

        try:

            router_routes_list = list(router.routes) if router else []

            def _keep_route(r: Any) -> bool:
                if r in router_routes_list:
                    return False
                if getattr(r, "path", None) == mount_path:
                    return False
                return True

            if hasattr(app, "router") and hasattr(app.router, "routes"):
                app.router.routes = [r for r in app.router.routes if _keep_route(r)]
            elif hasattr(app, "routes"):
                try:
                    app.routes = [r for r in app.routes if _keep_route(r)]
                except AttributeError:
                    pass

            logger.info("Dynamically unmounted routes for app '%s'", app_id)

            return True

        except Exception as exc:

            logger.error("Failed to unmount routes for app '%s': %s", app_id, exc)

            return False



    def reload_platform_integrations(self) -> None:

        """Sync app-bundled agents, workflows, and dynamic routers into active platform registries."""

        # 1. Hot-reload agents in server.py

        try:

            import server

            if hasattr(server, "load_agents"):

                server.AGENTS = server.load_agents()

                logger.info("Successfully reloaded platform agents registry with app-owned agents.")

        except Exception as exc:

            logger.warning("Could not hot-reload server.AGENTS: %s", exc)



        # 2. Hot-reload workflows in WorkflowEngine

        try:

            import core.config as _core_config  # noqa: F401
            from workflows.engine import WorkflowEngine

            # If an instance or singleton exists, invoke reload_app_workflows

            from routers.workflows import workflow_engine

            if hasattr(workflow_engine, "reload_app_workflows"):

                workflow_engine.reload_app_workflows(self.get_enabled_app_paths())

                logger.info("Successfully reloaded platform workflows with app-owned workflows.")

        except Exception as exc:

            logger.warning("Could not hot-reload workflow engine: %s", exc)



        # 3. Dynamic Router & Frontend Mounting / Unmounting

        try:

            import server

            app = getattr(server, "app", None)

            if app:

                enabled_apps = {p.name if isinstance(p, Path) else str(p) for p in self.get_enabled_app_paths()}

                mounted_ids = set(self._mounted_routers.keys()) | set(self._mounted_frontends.keys())

                for mounted_id in mounted_ids:

                    if mounted_id not in enabled_apps:

                        self.unmount_app_routes(mounted_id, app)

                for app_id in enabled_apps:

                    if app_id not in self._mounted_routers and app_id not in self._mounted_frontends:

                        self.mount_app_routes(app_id, app)

        except Exception as exc:

            logger.warning("Could not sync dynamic app routers: %s", exc)





# Global singleton instance

app_manager = AppManager()

