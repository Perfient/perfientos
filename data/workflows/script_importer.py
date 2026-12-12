"""
Python Script Workflow Importer, Vulnerability Scanner, and Dependency Analyzer for PerfientOS.

Allows users to import standalone `.py` scripts, `.zip` bundles, pasted Python code,
or local box folders as native workflows, scanning for security hazards and Python
dependencies prior to registration and isolated subprocess execution.
"""
from __future__ import annotations

import ast
import importlib.metadata
import importlib.util
import io
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path
from typing import Any

from core.apps.models import HazardCategory, HazardSeverity, SecurityHazard, SecurityStatus
from core.apps.scanner import AppSecurityScanner
import core.config as core_config
from workflows.models import StepType, WorkflowDefinition, WorkflowStep

logger = logging.getLogger(__name__)

_SKIP_DIR_NAMES = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".deps",
    "dist",
    "build",
}

_TEXT_EXTENSIONS = {
    ".py",
    ".txt",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".sh",
    ".bash",
    ".md",
    ".cfg",
    ".ini",
    ".env",
}

_COMMON_IMPORT_TO_PYPI: dict[str, str] = {
    "yaml": "pyyaml",
    "PIL": "pillow",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "dotenv": "python-dotenv",
    "dateutil": "python-dateutil",
    "Crypto": "pycryptodome",
    "Cryptodome": "pycryptodomex",
    "fitz": "pymupdf",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "jwt": "pyjwt",
    "magic": "python-magic",
    "multipart": "python-multipart",
    "OpenSSL": "pyopenssl",
    "ldap": "python-ldap",
    "telegram": "python-telegram-bot",
    "googleapiclient": "google-api-python-client",
    "google": "google-api-python-client",
    "sqlite_utils": "sqlite-utils",
}

_PROHIBITED_WORKFLOW_MODULES: dict[str, str] = {
    "fcntl": "Low-level file descriptor control via fcntl is prohibited in imported workflows",
    "resource": "Process resource manipulation via resource is prohibited in imported workflows",
    "mmap": "Raw memory mapping via mmap is prohibited in imported workflows",
}

_SAFE_YAML_LOADERS = {"SafeLoader", "CSafeLoader", "FullLoader"}
_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(.*)$")
_PIP_SPEC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\],=<>!~* ]*$")
_PEP723_BLOCK_RE = re.compile(r"(?ms)^# /// script\s*\n(.*?)^# ///\s*$")


class WorkflowSecurityBlockedError(ValueError):
    """Raised when a workflow script import fails critical vulnerability checks."""

    def __init__(self, report: dict[str, Any], message: str = "Workflow security scan found critical hazards"):
        super().__init__(message)
        self.report = report


def get_workflow_scripts_root() -> Path:
    """Return the root directory where imported Python workflow bundles are stored."""
    return Path(core_config.WORKFLOWS_DIR) / "scripts"


def _slugify_workflow_id(raw: str, fallback: str = "python-workflow") -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", str(raw or "").strip().lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return (slug or fallback)[:64]


def _humanize_name(slug_or_stem: str) -> str:
    cleaned = re.sub(r"[_-]+", " ", str(slug_or_stem or "").strip()).strip()
    if not cleaned:
        return "Python Workflow"
    return " ".join(w.capitalize() if not w.isupper() else w for w in cleaned.split())[:128]


def _iter_workspace_files(root: Path) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for fpath in sorted(root.rglob("*")):
        if not fpath.is_file():
            continue
        rel = fpath.relative_to(root)
        if any(part in _SKIP_DIR_NAMES for part in rel.parts[:-1]):
            continue
        items.append((fpath, rel.as_posix()))
    return items


def _find_python_entrypoint(source_dir: Path) -> tuple[str, list[str]]:
    py_files = [
        (fpath, rel)
        for fpath, rel in _iter_workspace_files(source_dir)
        if fpath.suffix.lower() == ".py"
    ]
    if not py_files:
        raise ValueError("No Python (.py) files found in the workflow source.")

    rel_list = [rel for _, rel in py_files]
    preferred = ("workflow.py", "main.py", "run.py", "app.py")
    top_level = [rel for rel in rel_list if "/" not in rel]

    for cand in preferred:
        if cand in top_level:
            return cand, rel_list

    for fpath, rel in py_files:
        if "/" in rel:
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
            if "__main__" in text:
                return rel, rel_list
        except Exception:
            continue

    if len(top_level) == 1:
        return top_level[0], rel_list
    if len(rel_list) == 1:
        return rel_list[0], rel_list

    for cand in preferred:
        for rel in rel_list:
            if Path(rel).name == cand:
                return rel, rel_list

    return (top_level[0] if top_level else rel_list[0]), rel_list


def _unwrap_single_root_dir(dest_dir: Path) -> None:
    entries = [p for p in dest_dir.iterdir() if p.name not in {"__MACOSX", ".DS_Store"}]
    if len(entries) == 1 and entries[0].is_dir():
        nested = entries[0]
        # Only unwrap if the nested directory contains python files/requirements directly or below
        for child in list(nested.iterdir()):
            target = dest_dir / child.name
            if not target.exists():
                shutil.move(str(child), str(target))
        shutil.rmtree(nested, ignore_errors=True)


def extract_workflow_source(
    dest_dir: Path,
    *,
    filename: str | None = None,
    file_bytes: bytes | None = None,
    raw_code: str | None = None,
    box_path: str | None = None,
) -> tuple[Path, str, list[str]]:
    """
    Materialize workflow source into `dest_dir` from `.py`, `.zip`, pasted code, or box path.
    Returns `(source_dir, entrypoint_rel_path, all_py_rel_paths)`.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    clean_name = Path(filename).name if filename else ""

    if file_bytes is not None and len(file_bytes) > 0:
        if clean_name.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(file_bytes)):
            dest_resolved = dest_dir.resolve()
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    member_parts = [p for p in Path(info.filename).parts if p not in ("", ".")]
                    if not member_parts or ".." in member_parts or member_parts[0] == "__MACOSX":
                        if ".." in member_parts:
                            raise ValueError(f"Unsafe zip path detected: {info.filename}")
                        continue
                    if member_parts[0].startswith(("/", "\\")) or ":" in member_parts[0]:
                        raise ValueError(f"Unsafe absolute zip path detected: {info.filename}")
                    target = (dest_resolved / Path(*member_parts)).resolve()
                    try:
                        target.relative_to(dest_resolved)
                    except ValueError as exc:
                        raise ValueError(f"Zip slip path detected: {info.filename}") from exc
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src_fh, target.open("wb") as dst_fh:
                        shutil.copyfileobj(src_fh, dst_fh)
            _unwrap_single_root_dir(dest_dir)
        else:
            script_name = clean_name if clean_name.lower().endswith(".py") else "workflow.py"
            safe_script_name = re.sub(r"[^A-Za-z0-9._-]", "_", script_name) or "workflow.py"
            if not safe_script_name.lower().endswith(".py"):
                safe_script_name = f"{safe_script_name}.py"
            (dest_dir / safe_script_name).write_bytes(file_bytes)
    elif raw_code and raw_code.strip():
        script_name = clean_name if (clean_name and clean_name.lower().endswith(".py")) else "workflow.py"
        safe_script_name = re.sub(r"[^A-Za-z0-9._-]", "_", script_name) or "workflow.py"
        (dest_dir / safe_script_name).write_text(raw_code, encoding="utf-8")
    elif box_path and box_path.strip():
        src = Path(box_path.strip()).expanduser()
        if not src.exists():
            raise ValueError(f"Box path not found: {src}")
        if src.is_file():
            if src.suffix.lower() == ".zip":
                return extract_workflow_source(dest_dir, filename=src.name, file_bytes=src.read_bytes())
            if src.suffix.lower() != ".py":
                raise ValueError("Box file path must point to a .py script or .zip archive.")
            shutil.copy2(src, dest_dir / src.name)
        elif src.is_dir():
            for child in src.iterdir():
                if child.name in _SKIP_DIR_NAMES:
                    continue
                target = dest_dir / child.name
                if child.is_dir():
                    shutil.copytree(child, target, dirs_exist_ok=True)
                else:
                    shutil.copy2(child, target)
        else:
            raise ValueError(f"Unsupported box path: {src}")
    else:
        raise ValueError("Provide a Python (.py) file, .zip archive, pasted Python code, or a box directory path.")

    entrypoint, all_py = _find_python_entrypoint(dest_dir)
    return dest_dir, entrypoint, all_py


def _scan_workflow_python_extras(fpath: Path, rel_path: str, hazards: list[SecurityHazard]) -> None:
    try:
        content = fpath.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(content, filename=str(fpath))
    except SyntaxError:
        return

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_mod = alias.name.split(".")[0]
                if top_mod in _PROHIBITED_WORKFLOW_MODULES:
                    hazards.append(
                        SecurityHazard(
                            severity=HazardSeverity.CRITICAL,
                            category=HazardCategory.SUSPICIOUS_IMPORT,
                            file=rel_path,
                            line=getattr(node, "lineno", None),
                            description=_PROHIBITED_WORKFLOW_MODULES[top_mod],
                            remediation="Remove low-level OS memory/descriptor primitives.",
                        )
                    )
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_mod = node.module.split(".")[0]
            if top_mod in _PROHIBITED_WORKFLOW_MODULES:
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.CRITICAL,
                        category=HazardCategory.SUSPICIOUS_IMPORT,
                        file=rel_path,
                        line=getattr(node, "lineno", None),
                        description=_PROHIBITED_WORKFLOW_MODULES[top_mod],
                        remediation="Remove low-level OS memory/descriptor primitives.",
                    )
                )

        if not isinstance(node, ast.Call):
            continue

        line_no = getattr(node, "lineno", None)
        func = node.func

        for kw in node.keywords:
            if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.WARNING,
                        category=HazardCategory.UNAUTHORIZED_PERMISSION,
                        file=rel_path,
                        line=line_no,
                        description="TLS certificate verification disabled (verify=False).",
                        remediation="Keep verify=True for HTTPS requests.",
                    )
                )

        if not isinstance(func, ast.Attribute):
            continue

        attr = func.attr
        obj_name = getattr(func.value, "id", "")

        if (obj_name == "pickle" and attr in {"load", "loads"}) or (
            obj_name == "marshal" and attr in {"load", "loads"}
        ) or (obj_name == "shelve" and attr == "open"):
            hazards.append(
                SecurityHazard(
                    severity=HazardSeverity.CRITICAL,
                    category=HazardCategory.CODE_INJECTION,
                    file=rel_path,
                    line=line_no,
                    description=f"Unsafe binary deserialization via {obj_name}.{attr}() can execute arbitrary code.",
                    remediation="Use JSON (json.loads) or YAML safe_load instead of pickle/marshal/shelve.",
                )
            )
        elif obj_name == "yaml" and attr == "load":
            has_safe_loader = any(
                kw.arg == "Loader" and (
                    (isinstance(kw.value, ast.Attribute) and kw.value.attr in _SAFE_YAML_LOADERS)
                    or (isinstance(kw.value, ast.Name) and kw.value.id in _SAFE_YAML_LOADERS)
                )
                for kw in node.keywords
            )
            if not has_safe_loader:
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.WARNING,
                        category=HazardCategory.CODE_INJECTION,
                        file=rel_path,
                        line=line_no,
                        description="yaml.load() without SafeLoader may construct arbitrary Python objects.",
                        remediation="Use yaml.safe_load(...) instead.",
                    )
                )
        elif obj_name == "os" and attr == "popen":
            hazards.append(
                SecurityHazard(
                    severity=HazardSeverity.CRITICAL,
                    category=HazardCategory.SUBPROCESS_EXECUTION,
                    file=rel_path,
                    line=line_no,
                    description="Direct shell execution via os.popen() is prohibited.",
                    remediation="Use PerfientOS APIs or parameterized subprocess without shell invocation.",
                )
            )
        elif obj_name == "subprocess" and attr in {"run", "Popen", "call", "check_output", "check_call"}:
            has_shell_true = any(
                kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in node.keywords
            )
            if not has_shell_true:
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.WARNING,
                        category=HazardCategory.SUBPROCESS_EXECUTION,
                        file=rel_path,
                        line=line_no,
                        description=f"Subprocess invocation via subprocess.{attr}() detected.",
                        remediation="Ensure only fixed, trusted command arguments are passed.",
                    )
                )
        elif obj_name == "importlib" and attr == "import_module":
            if node.args and not isinstance(node.args[0], ast.Constant):
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.WARNING,
                        category=HazardCategory.CODE_INJECTION,
                        file=rel_path,
                        line=line_no,
                        description="Dynamic module loading via importlib.import_module() with non-constant name.",
                        remediation="Prefer explicit static imports so dependencies can be audited.",
                    )
                )


def _scan_requirements_security(fpath: Path, rel_path: str, hazards: list[SecurityHazard]) -> None:
    try:
        lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return
    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lower = stripped.lower()
        if "--extra-index-url" in lower or "--index-url" in lower or "--trusted-host" in lower:
            hazards.append(
                SecurityHazard(
                    severity=HazardSeverity.WARNING,
                    category=HazardCategory.SUSPICIOUS_IMPORT,
                    file=rel_path,
                    line=idx,
                    description=f"Custom package index flag detected in requirements: {stripped}",
                    remediation="Install dependencies only from trusted PyPI packages.",
                )
            )
        elif "http://" in lower or "git+http://" in lower:
            hazards.append(
                SecurityHazard(
                    severity=HazardSeverity.WARNING,
                    category=HazardCategory.SUSPICIOUS_IMPORT,
                    file=rel_path,
                    line=idx,
                    description=f"Unencrypted HTTP package source detected: {stripped}",
                    remediation="Use standard PyPI package specifiers or HTTPS sources.",
                )
            )


def scan_python_workflow_security(source_dir: Path) -> dict[str, Any]:
    """Scan all files in `source_dir` for vulnerabilities, secrets, and dangerous Python calls."""
    hazards: list[SecurityHazard] = []
    scanned_count = 0

    for fpath, rel_path in _iter_workspace_files(source_dir):
        ext = fpath.suffix.lower()
        name_lower = fpath.name.lower()
        if ext not in _TEXT_EXTENSIONS and not name_lower.startswith(".env"):
            continue
        scanned_count += 1
        AppSecurityScanner._scan_text_file(fpath, rel_path, hazards)
        if ext == ".py":
            AppSecurityScanner._scan_python_ast(fpath, rel_path, hazards)
            _scan_workflow_python_extras(fpath, rel_path, hazards)
        elif name_lower.startswith("requirements") and ext == ".txt":
            _scan_requirements_security(fpath, rel_path, hazards)

    # Deduplicate identical hazards on same file/line/description
    seen: set[tuple[str, str, int | None, str]] = set()
    unique_hazards: list[SecurityHazard] = []
    for h in hazards:
        key = (h.severity.value, h.file, h.line, h.description)
        if key not in seen:
            seen.add(key)
            unique_hazards.append(h)

    critical_count = sum(1 for h in unique_hazards if h.severity == HazardSeverity.CRITICAL)
    warning_count = sum(1 for h in unique_hazards if h.severity == HazardSeverity.WARNING)
    score = max(0, 100 - (critical_count * 35) - (warning_count * 10))

    if critical_count > 0:
        status = SecurityStatus.BLOCKED.value
        passed = False
    elif warning_count > 0:
        status = SecurityStatus.WARNING.value
        passed = True
    else:
        status = SecurityStatus.VERIFIED.value
        passed = True

    return {
        "passed": passed,
        "status": status,
        "score": score,
        "scanned_files_count": scanned_count,
        "critical_count": critical_count,
        "warning_count": warning_count,
        "hazards": [h.model_dump() for h in unique_hazards],
    }


def _collect_local_module_names(source_dir: Path) -> set[str]:
    names: set[str] = set()
    for fpath, rel in _iter_workspace_files(source_dir):
        rel_obj = Path(rel)
        if fpath.suffix.lower() == ".py":
            names.add(fpath.stem)
            if fpath.name == "__init__.py" and rel_obj.parent.parts:
                names.add(rel_obj.parent.parts[0])
    for child in source_dir.iterdir():
        if child.is_dir() and child.name not in _SKIP_DIR_NAMES and (child / "__init__.py").is_file():
            names.add(child.name)
    return names


def _parse_req_lines(lines: list[str]) -> list[tuple[str, str]]:
    specs: list[tuple[str, str]] = []
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _REQ_NAME_RE.match(line)
        if m:
            pkg_name = m.group(1)
            specs.append((pkg_name, line))
    return specs


def _is_module_or_pkg_installed(import_name: str, pkg_name: str, source_dir: Path) -> bool:
    deps_dir = source_dir / ".deps"
    added = False
    if deps_dir.is_dir() and str(deps_dir) not in sys.path:
        sys.path.insert(0, str(deps_dir))
        added = True
    try:
        if import_name:
            try:
                if importlib.util.find_spec(import_name) is not None:
                    return True
            except Exception:
                pass
        for cand in {pkg_name, pkg_name.replace("-", "_"), pkg_name.replace("_", "-")}:
            if not cand:
                continue
            try:
                importlib.metadata.distribution(cand)
                return True
            except Exception:
                continue
        return False
    finally:
        if added and str(deps_dir) in sys.path:
            sys.path.remove(str(deps_dir))


def scan_python_dependencies(source_dir: Path) -> dict[str, Any]:
    """Extract and classify stdlib, local, and third-party Python dependencies."""
    stdlib_names = set(getattr(sys, "stdlib_module_names", set())) | set(sys.builtin_module_names)
    local_names = _collect_local_module_names(source_dir)

    declared_reqs: list[tuple[str, str, str]] = []  # (pkg_name, full_spec, source_file)
    for fpath, rel in _iter_workspace_files(source_dir):
        name_lower = fpath.name.lower()
        if name_lower == "requirements.txt" or (name_lower.startswith("requirements") and fpath.suffix.lower() == ".txt"):
            for pkg, spec in _parse_req_lines(fpath.read_text(encoding="utf-8", errors="ignore").splitlines()):
                declared_reqs.append((pkg, spec, rel))
        elif name_lower == "pyproject.toml":
            try:
                tdata = tomllib.loads(fpath.read_text(encoding="utf-8", errors="ignore"))
                proj_deps = (tdata.get("project") or {}).get("dependencies") or []
                for pkg, spec in _parse_req_lines([str(d) for d in proj_deps]):
                    declared_reqs.append((pkg, spec, rel))
            except Exception:
                pass

    ast_imports: dict[str, set[str]] = {}
    for fpath, rel in _iter_workspace_files(source_dir):
        if fpath.suffix.lower() != ".py":
            continue
        text = fpath.read_text(encoding="utf-8", errors="ignore")
        # Support PEP 723 inline script metadata
        for block in _PEP723_BLOCK_RE.findall(text):
            cleaned_toml = "\n".join(
                ln[2:] if ln.startswith("# ") else (ln[1:] if ln.startswith("#") else ln)
                for ln in block.splitlines()
            )
            try:
                meta = tomllib.loads(cleaned_toml)
                for pkg, spec in _parse_req_lines([str(d) for d in (meta.get("dependencies") or [])]):
                    declared_reqs.append((pkg, spec, f"{rel}#pep723"))
            except Exception:
                pass
        try:
            tree = ast.parse(text, filename=str(fpath))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top:
                        ast_imports.setdefault(top, set()).add(rel)
            elif isinstance(node, ast.ImportFrom):
                if getattr(node, "level", 0) and node.level > 0:
                    continue
                if node.module:
                    top = node.module.split(".")[0]
                    if top:
                        ast_imports.setdefault(top, set()).add(rel)

    stdlib_used: list[str] = []
    local_used: list[str] = []
    third_party_map: dict[str, dict[str, Any]] = {}

    for mod_name in sorted(ast_imports):
        if mod_name == "__future__":
            continue
        if mod_name in local_names:
            local_used.append(mod_name)
        elif mod_name in stdlib_names:
            stdlib_used.append(mod_name)
        else:
            pkg_name = _COMMON_IMPORT_TO_PYPI.get(mod_name, mod_name)
            pkg_key = pkg_name.lower()
            installed = _is_module_or_pkg_installed(mod_name, pkg_name, source_dir)
            third_party_map[pkg_key] = {
                "import_name": mod_name,
                "package_name": pkg_name,
                "spec": pkg_name,
                "installed": installed,
                "source": ", ".join(sorted(ast_imports[mod_name])),
            }

    req_specs_summary: list[str] = []
    for pkg_name, spec, src_file in declared_reqs:
        req_specs_summary.append(spec)
        pkg_key = pkg_name.lower()
        if pkg_key in third_party_map:
            third_party_map[pkg_key]["spec"] = spec
            third_party_map[pkg_key]["declared_in"] = src_file
        else:
            import_guess = next((k for k, v in _COMMON_IMPORT_TO_PYPI.items() if v.lower() == pkg_key), pkg_name.replace("-", "_"))
            installed = _is_module_or_pkg_installed(import_guess, pkg_name, source_dir)
            third_party_map[pkg_key] = {
                "import_name": import_guess,
                "package_name": pkg_name,
                "spec": spec,
                "installed": installed,
                "source": src_file,
                "declared_in": src_file,
            }

    third_party = sorted(third_party_map.values(), key=lambda item: item["package_name"].lower())
    missing_packages = [item["spec"] for item in third_party if not item["installed"]]
    installed_packages = [item["package_name"] for item in third_party if item["installed"]]

    return {
        "stdlib": stdlib_used,
        "local": sorted(set(local_used)),
        "third_party": third_party,
        "missing_packages": missing_packages,
        "installed_packages": installed_packages,
        "requirements_txt": req_specs_summary,
    }


def _extract_detected_env_keys(source_dir: Path) -> list[str]:
    env_keys: set[str] = set()
    for fpath, _ in _iter_workspace_files(source_dir):
        if fpath.suffix.lower() != ".py":
            continue
        try:
            tree = ast.parse(fpath.read_text(encoding="utf-8", errors="ignore"), filename=str(fpath))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                if attr == "getenv" and getattr(node.func.value, "id", "") == "os":
                    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                        env_keys.add(node.args[0].value)
                elif attr == "get" and isinstance(node.func.value, ast.Attribute):
                    if node.func.value.attr == "environ" and getattr(node.func.value.value, "id", "") == "os":
                        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                            env_keys.add(node.args[0].value)
            elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute):
                if node.value.attr == "environ" and getattr(node.value.value, "id", "") == "os":
                    sl = node.slice
                    if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                        env_keys.add(sl.value)
    return sorted(env_keys)


def infer_workflow_metadata(
    source_dir: Path,
    entrypoint: str,
    *,
    original_filename: str | None = None,
) -> dict[str, Any]:
    """Infer workflow ID, title, description, and env keys from the Python script."""
    entry_path = source_dir / entrypoint
    content = entry_path.read_text(encoding="utf-8", errors="ignore")

    doc_desc = ""
    try:
        tree = ast.parse(content, filename=str(entry_path))
        raw_doc = ast.get_docstring(tree) or ""
        doc_desc = raw_doc.strip()
    except SyntaxError:
        pass

    comment_title = ""
    comment_desc = ""
    for line in content.splitlines()[:25]:
        stripped = line.strip()
        if not stripped.startswith("#"):
            if stripped:
                break
            continue
        body = stripped.lstrip("#").strip()
        lower = body.lower()
        if lower.startswith(("title:", "workflow:", "name:")):
            comment_title = body.split(":", 1)[1].strip()
        elif lower.startswith("description:"):
            comment_desc = body.split(":", 1)[1].strip()

    stem = Path(entrypoint).stem
    if stem in {"workflow", "main", "run", "app"} and original_filename:
        orig_stem = Path(original_filename).stem
        if orig_stem:
            stem = orig_stem

    wf_id = _slugify_workflow_id(comment_title or stem, fallback="python-workflow")
    wf_name = (comment_title or _humanize_name(stem))[:128]
    description = comment_desc or (doc_desc.splitlines()[0].strip() if doc_desc else f"Python workflow script ({entrypoint})")
    if len(description) > 500:
        description = description[:497] + "..."

    return {
        "id": wf_id,
        "name": wf_name,
        "description": description,
        "entrypoint": entrypoint,
        "detected_env_keys": _extract_detected_env_keys(source_dir),
    }


def inspect_python_workflow(
    *,
    filename: str | None = None,
    file_bytes: bytes | None = None,
    raw_code: str | None = None,
    box_path: str | None = None,
) -> dict[str, Any]:
    """Extract into temporary staging dir and inspect vulnerabilities, dependencies, and metadata."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="perfient_wf_inspect_"))
    try:
        source_dir, entrypoint, python_files = extract_workflow_source(
            tmp_dir,
            filename=filename,
            file_bytes=file_bytes,
            raw_code=raw_code,
            box_path=box_path,
        )
        security_report = scan_python_workflow_security(source_dir)
        dependencies = scan_python_dependencies(source_dir)
        metadata = infer_workflow_metadata(source_dir, entrypoint, original_filename=filename)
        return {
            "ok": True,
            "metadata": metadata,
            "python_files": python_files,
            "security_report": security_report,
            "dependencies": dependencies,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def install_workflow_dependencies(target_dir: Path, packages: list[str]) -> dict[str, Any]:
    """Install sanitized Python dependencies into `<target_dir>/.deps`."""
    safe_specs: list[str] = []
    for raw in packages:
        spec = str(raw or "").strip()
        if not spec or spec.startswith("-"):
            continue
        if not _PIP_SPEC_RE.match(spec):
            continue
        safe_specs.append(spec)

    if not safe_specs:
        return {"attempted": [], "installed": [], "ok": True, "output": "", "error": ""}

    deps_dir = target_dir / ".deps"
    deps_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-input",
        "--target",
        str(deps_dir),
        *safe_specs,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        ok = proc.returncode == 0
        output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[:8000]
        return {
            "attempted": safe_specs,
            "installed": safe_specs if ok else [],
            "ok": ok,
            "output": output,
            "error": "" if ok else (proc.stderr or proc.stdout or f"pip exited with {proc.returncode}").strip()[:1500],
        }
    except Exception as exc:
        return {
            "attempted": safe_specs,
            "installed": [],
            "ok": False,
            "output": "",
            "error": str(exc),
        }


def parse_workflow_inputs_text(raw: str | None) -> dict[str, Any]:
    """Parse JSON/YAML/plain-text workflow default inputs into a dictionary."""
    text = str(raw or "").strip()
    if not text:
        return {}
    import json
    import yaml

    try:
        parsed_json = json.loads(text)
        if isinstance(parsed_json, dict):
            return parsed_json
    except Exception:
        pass
    try:
        parsed_yaml = yaml.safe_load(text)
        if isinstance(parsed_yaml, dict):
            return parsed_yaml
    except Exception:
        pass
    return {"prompt": text, "query": text, "topic": text}


def persist_python_workflow(
    *,
    filename: str | None = None,
    file_bytes: bytes | None = None,
    raw_code: str | None = None,
    box_path: str | None = None,
    workflow_id: str | None = None,
    name: str | None = None,
    description: str | None = None,
    category: str | None = None,
    trigger_type: str | None = None,
    schedule: str | None = None,
    event_trigger: str | None = None,
    default_inputs: dict[str, Any] | None = None,
    output_destination_path: str | None = None,
    install_dependencies: bool = False,
    force: bool = False,
    engine: Any | None = None,
) -> dict[str, Any]:
    """Scan, persist, optionally install dependencies, and register an imported Python workflow."""
    stage_dir = Path(tempfile.mkdtemp(prefix="perfient_wf_stage_"))
    try:
        source_dir, entrypoint, python_files = extract_workflow_source(
            stage_dir,
            filename=filename,
            file_bytes=file_bytes,
            raw_code=raw_code,
            box_path=box_path,
        )
        security_report = scan_python_workflow_security(source_dir)
        if security_report["critical_count"] > 0 and not force:
            first_msg = security_report["hazards"][0]["description"] if security_report["hazards"] else "Critical hazard detected"
            raise WorkflowSecurityBlockedError(
                security_report,
                f"Security scan blocked workflow import ({security_report['critical_count']} critical hazard(s)): {first_msg}",
            )

        dependencies = scan_python_dependencies(source_dir)
        inferred = infer_workflow_metadata(source_dir, entrypoint, original_filename=filename)

        final_id = _slugify_workflow_id(workflow_id or inferred["id"], fallback="python-workflow")
        final_name = (name or inferred["name"] or final_id)[:128]
        final_desc = (description if description is not None else inferred["description"])[:1000]
        final_category = (category or "Python Automation").strip() or "Python Automation"
        final_trigger = (trigger_type or "manual").strip().lower()
        if final_trigger not in {"manual", "scheduled", "event"}:
            final_trigger = "manual"
        final_dest = (output_destination_path or "/data/Documents/Workflow_Outcomes").strip()

        scripts_root = get_workflow_scripts_root()
        scripts_root.mkdir(parents=True, exist_ok=True)
        target_dir = (scripts_root / final_id).resolve()
        try:
            target_dir.relative_to(scripts_root.resolve())
        except ValueError as exc:
            raise ValueError(f"Invalid workflow ID path: {final_id}") from exc

        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        shutil.copytree(source_dir, target_dir)

        dep_install: dict[str, Any] | None = None
        if install_dependencies and dependencies.get("missing_packages"):
            dep_install = install_workflow_dependencies(target_dir, dependencies["missing_packages"])
            if dep_install.get("ok"):
                dependencies = scan_python_dependencies(target_dir)

        wf_def = WorkflowDefinition(
            id=final_id,
            name=final_name,
            description=final_desc,
            category=final_category,
            enabled=True,
            trigger_type=final_trigger,
            schedule=(schedule or "").strip() if final_trigger == "scheduled" else "",
            event_trigger=(event_trigger or "").strip() if final_trigger == "event" else "",
            default_inputs=dict(default_inputs or {}),
            output_destination={
                "type": "storage",
                "path": final_dest,
                "label": f"Perfient Storage: {final_dest}",
                "description": "Executed Python workflow outputs and Chat summary.",
            },
            initial_step="run_python_script",
            steps=[
                WorkflowStep(
                    id="run_python_script",
                    name=f"Run {Path(entrypoint).name}",
                    type=StepType.PYTHON,
                    config={
                        "entrypoint": entrypoint,
                        "dependencies": [d["spec"] for d in dependencies.get("third_party", [])],
                        "missing_packages": dependencies.get("missing_packages", []),
                        "env_keys": inferred.get("detected_env_keys", []),
                        "security_status": security_report["status"],
                        "security_score": security_report["score"],
                        "timeout_seconds": 300,
                    },
                    timeout_seconds=300,
                    next_step=None,
                )
            ],
        )

        if engine is None:
            from workflows.engine import workflow_engine as _default_engine
            engine = _default_engine
        engine.register_workflow(wf_def)

        return {
            "ok": True,
            "workflow": wf_def.model_dump(),
            "python_files": python_files,
            "security_report": security_report,
            "dependencies": dependencies,
            "dependency_install": dep_install,
        }
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
