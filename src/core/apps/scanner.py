"""
App Package Security Hazard Scanner for PerfientOS.
Performs static AST code analysis, regex secret scanning, path traversal checks,
and permission boundary verification on untrusted app packages.
"""
from __future__ import annotations
import ast
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

import yaml

from core.apps.models import (
    AppManifest,
    AppPermissions,
    HazardCategory,
    HazardSeverity,
    SecurityHazard,
    SecurityScanReport,
    SecurityStatus,
)

logger = logging.getLogger(__name__)

# Patterns for hardcoded secrets and credentials
SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"), "Raw private key detected in source code"),
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "Hardcoded OpenAI / API secret key detected"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{35}"), "Hardcoded Google / Gemini API key detected"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "Hardcoded AWS Access Key ID detected"),
    (re.compile(r"""(?i)(?:api[_-]?key|secret|password|token)\s*=\s*['"][a-zA-Z0-9_\-\.\/]{16,}['"]"""), "Possible hardcoded credential or token assignment"),
    (re.compile(r"""ghp_[a-zA-Z0-9]{36}"""), "Hardcoded GitHub Personal Access Token detected"),
    (re.compile(r"""eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}"""), "Hardcoded JWT Token detected"),
]

_ENV_TEMPLATE_FILENAMES = {".env.example", ".env.sample", ".env.template", ".env.local.example"}
_PLACEHOLDER_SECRET_MARKERS = (
    "MY_",
    "YOUR_",
    "YOUR-",
    "EXAMPLE",
    "SAMPLE",
    "CHANGE_ME",
    "CHANGE-ME",
    "CHANGEME",
    "REPLACE_ME",
    "REPLACE-ME",
    "DUMMY",
    "PLACEHOLDER",
    "TEST-",
    "TEST_",
    "FAKE",
    "MOCK",
    "LOCAL-DEV",
)
_GENERIC_CREDENTIAL_DESC = "Possible hardcoded credential or token assignment"
_ES_RELATIVE_IMPORT_RE = re.compile(
    r"^\s*(?:import|export|\}?\s*from)\b.*['\"][^'\"]*\.\./"
    r"|\b(?:import|require)\s*\(\s*['\"][^'\"]*\.\./"
)
_BUNDLER_CONFIG_FILENAMES = {
    "jest.config.js",
    "jest.config.ts",
    "jest.config.mjs",
    "jest.config.cjs",
    "vitest.config.js",
    "vitest.config.ts",
    "vitest.config.mjs",
    "vite.config.js",
    "vite.config.ts",
    "vite.config.mjs",
    "next.config.js",
    "next.config.ts",
    "next.config.mjs",
    "webpack.config.js",
    "babel.config.js",
    "babel.config.cjs",
    "metro.config.js",
}
_CSS_REL_URL_RE = re.compile(r"url\(\s*['\"]?[^'\")]*\.\./")
_MD_REL_LINK_RE = re.compile(r"\[[^\]]*\]\(\s*[^)\s]*\.\./")
_TEST_PATH_SEGMENTS = {"tests", "__tests__", "test", "spec", "specs", "fixtures"}
_TEST_FILENAME_RE = re.compile(r"(?:^test_|[._-](?:test|spec)\.)")
_SENSITIVE_RELATIVE_TARGET_RE = re.compile(
    r"(?i)\.\./[^\s'\"]*(?:etc/|proc/|sys/|dev/|root/|shadow|passwd|sudoers|\.ssh|\.aws|docker\.sock|win\.ini)"
)
_REL_PARENT_CHAIN_RE = re.compile(r"(?:\.\./)+")
_JS_MOCK_REL_RE = re.compile(r"\b(?:vi|jest)\.(?:mock|doMock|unmock|importActual)\s*\(\s*['\"][^'\"]*\.\./")
_LOCAL_FS_OR_EXEC_CALL_RE = re.compile(
    r"(?:\bfs\.|\bshutil\.|\bos\.(?:system|popen|remove|unlink|rmdir|chmod|chown|open|path)\b|\bsubprocess\."
    r"|\b(?:readFileSync|readFile|writeFileSync|writeFile|openSync|createReadStream"
    r"|open|fopen|Path|read_text|read_bytes|write_text|write_bytes"
    r"|execSync|execFile|spawnSync|spawn|system|popen|unlinkSync|unlink"
    r"|rmSync|rmdirSync|copyFileSync|chmodSync|chownSync)\s*\()"
)
_BENIGN_SECURITY_TEST_PROBE_RE = re.compile(
    r"(?:\bexpect\s*\(|\bassert(?:\.[A-Za-z0-9_]+)?\s*\("
    r"|\b(?:page\.goto|request\.(?:get|post|put|delete|patch|fetch)|fetch|axios\.(?:get|post))\s*\(\s*['\"](?:/|https?://(?:localhost|127\.0\.0\.1)\b)"
    r"|^\s*['\"][A-Za-z0-9_.-]+['\"]\s*:\s*['\"][^'\"]+['\"]\s*,?\s*$"
    r"|^\s*[\(\[]\s*['\"][^'\"]+['\"]\s*,\s*(?:status\.HTTP_4\d\d_[A-Z_]+|4\d\d|False|None)\b)"
)


def _is_benign_security_test_probe(line: str, *, is_test_file: bool, forbidden: str) -> bool:
    """Allow negative security assertions/HTTP probes in test files while blocking real FS/exec calls."""
    if not is_test_file or forbidden not in {"/etc/passwd", "../../", "..\\..\\"}:
        return False
    if _LOCAL_FS_OR_EXEC_CALL_RE.search(line):
        return False
    return bool(_BENIGN_SECURITY_TEST_PROBE_RE.search(line))


def _is_benign_relative_parent_ref(
    line: str,
    prev_line: str,
    *,
    is_js_ts: bool,
    is_bundler_cfg: bool,
    is_test_file: bool,
    ext: str,
    rel_depth: int = 0,
) -> bool:
    """Allow relative module imports, doc links, and repo-internal refs while blocking escapes/system targets."""
    if _SENSITIVE_RELATIVE_TARGET_RE.search(line):
        return False
    if is_bundler_cfg or ext == ".md" or is_test_file:
        return True
    if ext in {".yml", ".yaml"} and rel_depth > 0:
        chains = _REL_PARENT_CHAIN_RE.findall(line)
        if chains and max(chain.count("../") for chain in chains) <= rel_depth:
            return True
    if ext == ".css" and _CSS_REL_URL_RE.search(line):
        return True
    if not is_js_ts:
        return False
    if _ES_RELATIVE_IMPORT_RE.search(line) or _JS_MOCK_REL_RE.search(line):
        return True
    if line.lstrip().startswith(("//", "/*", "*")):
        return True
    prev_trimmed = prev_line.rstrip()
    if prev_trimmed.endswith(("import(", "require(", "vi.mock(", "jest.mock(", "from")) and line.strip().startswith(
        ("'", '"')
    ):
        return True
    return False

# Sensitive system paths that unprivileged apps must never reference
FORBIDDEN_PATH_SUBSTRINGS = [
    "/etc/shadow",
    "/etc/passwd",
    "/etc/sudoers",
    "/host-root",
    "/var/run/docker.sock",
    "/sys/class",
    "/proc/kcore",
    "/dev/mem",
    "/dev/kmem",
    "..\\..\\",
    "../../",
]

# Prohibited Python calls that indicate code injection or unsafe execution
DANGEROUS_CALLS = {
    "eval": "Use of eval() allows arbitrary code execution",
    "exec": "Use of exec() allows arbitrary code execution",
    "compile": "Dynamic compilation with compile() allows code injection",
    "__import__": "Dynamic __import__() can bypass import restrictions",
}

# Suspicious modules that require explicit permissions or are blocked
FORBIDDEN_MODULES = {
    "ctypes": "Low-level memory access via ctypes is prohibited in App Hub packages",
    "pty": "PTY spawning is prohibited",
}


class AppSecurityScanner:
    """Scans an App Package directory before installation."""

    @classmethod
    def scan_package(cls, package_dir: Path, allow_inferred_manifest: bool = False) -> SecurityScanReport:
        hazards: list[SecurityHazard] = []
        verified_caps: list[str] = []
        scanned_count = 0

        # 1. Check required or inferred manifests
        manifest_file = package_dir / "perfient.yaml"
        permissions_file = package_dir / "permissions.yaml"
        manifest: AppManifest | None = None
        perms: AppPermissions | None = None

        if not manifest_file.is_file():
            if allow_inferred_manifest:
                try:
                    from core.apps.detector import detect_project
                    profile = detect_project(package_dir)
                    perms = profile.inferred_permissions
                    verified_caps.append(f"inferred:{profile.id}:{profile.version}")
                    verified_caps.append(f"trust_tier:{profile.trust_tier}")
                    verified_caps.append(f"archetype:{profile.archetype}")
                    if perms.access.require_auth:
                        verified_caps.append("auth:gateway_enforced")
                    verified_caps.append(f"rbac:{perms.access.access_mode}")
                    if not perms.network.outbound:
                        verified_caps.append("network:default_deny")
                    if profile.trust_tier == "static_sandbox":
                        verified_caps.append("csp:strict")
                except Exception as exc:
                    hazards.append(
                        SecurityHazard(
                            severity=HazardSeverity.CRITICAL,
                            category=HazardCategory.UNAUTHORIZED_PERMISSION,
                            file="perfient.yaml",
                            description=f"Could not infer app manifest: {exc}",
                        )
                    )
                    return SecurityScanReport(
                        passed=False,
                        status=SecurityStatus.BLOCKED,
                        score=0,
                        scanned_files_count=0,
                        hazards=hazards,
                        verified_capabilities=[],
                        timestamp=time.time(),
                    )
            else:
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.CRITICAL,
                        category=HazardCategory.UNAUTHORIZED_PERMISSION,
                        file="perfient.yaml",
                        description="Missing required manifest file 'perfient.yaml'",
                    )
                )
                return SecurityScanReport(
                    passed=False,
                    status=SecurityStatus.BLOCKED,
                    score=0,
                    scanned_files_count=0,
                    hazards=hazards,
                    verified_capabilities=[],
                    timestamp=time.time(),
                )
        else:
            # Parse perfient.yaml
            try:
                manifest_data = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
                manifest = AppManifest.model_validate(manifest_data)
                verified_caps.append(f"manifest:{manifest.id}:{manifest.version}")
                verified_caps.append(f"trust_tier:{manifest.trust_tier}")
                verified_caps.append(f"archetype:{manifest.archetype}")
            except Exception as exc:
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.CRITICAL,
                        category=HazardCategory.UNAUTHORIZED_PERMISSION,
                        file="perfient.yaml",
                        description=f"Invalid 'perfient.yaml' manifest: {exc}",
                    )
                )

        # Parse permissions.yaml
        if permissions_file.is_file():
            try:
                perm_data = yaml.safe_load(permissions_file.read_text(encoding="utf-8")) or {}
                perms = AppPermissions.model_validate(perm_data)
                if perms.storage.read:
                    verified_caps.append(f"storage:read:{len(perms.storage.read)}")
                if perms.storage.write:
                    verified_caps.append(f"storage:write:{len(perms.storage.write)}")
                if perms.models.chat:
                    verified_caps.append(f"models:chat:{','.join(perms.models.chat)}")
                if perms.tools:
                    verified_caps.append(f"tools:{len(perms.tools)}")
                if perms.access.require_auth:
                    verified_caps.append("auth:gateway_enforced")
                verified_caps.append(f"rbac:{perms.access.access_mode}")
                if not perms.network.outbound:
                    verified_caps.append("network:default_deny")
                if manifest and manifest.trust_tier == "static_sandbox":
                    verified_caps.append("csp:strict")
            except Exception as exc:
                hazards.append(
                    SecurityHazard(
                        severity=HazardSeverity.CRITICAL,
                        category=HazardCategory.UNAUTHORIZED_PERMISSION,
                        file="permissions.yaml",
                        description=f"Invalid 'permissions.yaml' specification: {exc}",
                    )
                )

        # 2. Scan all files inside package
        package_resolved = package_dir.resolve()
        skip_compiled_bundle = bool(manifest and manifest.auto_adapted)
        for root, dirs, files in os.walk(package_dir):
            # Ignore __pycache__, .git, node_modules, and compiled output bundles for auto-adapted SPAs
            ignored = {"__pycache__", ".git", ".pytest_cache", "node_modules"}
            if skip_compiled_bundle:
                ignored.update({"dist", "build"})
            dirs[:] = [d for d in dirs if d not in ignored]
            for fname in files:
                fpath = Path(root) / fname
                rel_path = fpath.relative_to(package_dir).as_posix()
                scanned_count += 1

                # Symlink escape check
                if fpath.is_symlink():
                    try:
                        fpath.resolve().relative_to(package_resolved)
                    except ValueError:
                        hazards.append(
                            SecurityHazard(
                                severity=HazardSeverity.CRITICAL,
                                category=HazardCategory.PATH_TRAVERSAL,
                                file=rel_path,
                                description="Symlink points outside package boundary",
                                remediation="Remove symlinks targeting external host paths.",
                            )
                        )
                        continue

                # Check secret patterns & path traversal in text files
                ext = fpath.suffix.lower()
                if ext in {
                    ".py", ".yaml", ".yml", ".json", ".md", ".js", ".jsx", ".ts", ".tsx",
                    ".mjs", ".cjs", ".html", ".css", ".sh", ".env", ".toml", ".example",
                }:
                    cls._scan_text_file(fpath, rel_path, hazards)

                # Detailed Python AST check
                if ext == ".py":
                    cls._scan_python_ast(fpath, rel_path, hazards)

        # Compute security score & final status
        critical_count = sum(1 for h in hazards if h.severity == HazardSeverity.CRITICAL)
        warning_count = sum(1 for h in hazards if h.severity == HazardSeverity.WARNING)

        score = max(0, 100 - (critical_count * 50) - (warning_count * 15))
        if critical_count > 0:
            status = SecurityStatus.BLOCKED
            passed = False
        elif warning_count > 0:
            status = SecurityStatus.WARNING
            passed = True
        else:
            status = SecurityStatus.VERIFIED
            passed = True

        return SecurityScanReport(
            passed=passed,
            status=status,
            score=score,
            scanned_files_count=scanned_count,
            hazards=hazards,
            verified_capabilities=verified_caps,
            timestamp=time.time(),
        )

    @classmethod
    def _scan_text_file(cls, fpath: Path, rel_path: str, hazards: list[SecurityHazard]) -> None:
        try:
            content = fpath.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return

        lines = content.splitlines()
        ext = fpath.suffix.lower()
        fname_lower = fpath.name.lower()
        is_env_template = fname_lower in _ENV_TEMPLATE_FILENAMES
        is_js_ts = ext in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
        is_bundler_cfg = fname_lower in _BUNDLER_CONFIG_FILENAMES or (
            fname_lower.startswith("tsconfig") and ext == ".json"
        )
        rel_path_obj = Path(rel_path)
        rel_parts = set(rel_path_obj.parts[:-1])
        rel_depth = max(0, len(rel_path_obj.parts) - 1)
        is_test_file = bool(rel_parts & _TEST_PATH_SEGMENTS) or bool(_TEST_FILENAME_RE.search(fname_lower))

        prev_nonblank = ""
        for idx, line in enumerate(lines, start=1):
            # Check forbidden path references (allowing standard relative imports/configs/links)
            for forbidden in FORBIDDEN_PATH_SUBSTRINGS:
                if forbidden in line:
                    if forbidden == "../../" and _is_benign_relative_parent_ref(
                        line,
                        prev_nonblank,
                        is_js_ts=is_js_ts,
                        is_bundler_cfg=is_bundler_cfg,
                        is_test_file=is_test_file,
                        ext=ext,
                        rel_depth=rel_depth,
                    ):
                        continue
                    if _is_benign_security_test_probe(line, is_test_file=is_test_file, forbidden=forbidden):
                        continue
                    hazards.append(
                        SecurityHazard(
                            severity=HazardSeverity.CRITICAL,
                            category=HazardCategory.PATH_TRAVERSAL,
                            file=rel_path,
                            line=idx,
                            description=f"Forbidden system path access or escape: '{forbidden}'",
                            remediation="Use scoped app storage paths (/app-data/<app-id>) or SDK storage functions.",
                        )
                    )

            # Check hardcoded secrets (ignoring test fixtures & placeholder values on generic assignments)
            for pattern, desc in SECRET_PATTERNS:
                if pattern.search(line):
                    if desc == _GENERIC_CREDENTIAL_DESC:
                        if is_test_file or is_env_template or ext == ".md":
                            continue
                        if any(m in line.upper() for m in _PLACEHOLDER_SECRET_MARKERS):
                            continue
                    elif is_env_template and any(m in line.upper() for m in _PLACEHOLDER_SECRET_MARKERS):
                        continue
                    hazards.append(
                        SecurityHazard(
                            severity=HazardSeverity.CRITICAL,
                            category=HazardCategory.HARDCODED_SECRET,
                            file=rel_path,
                            line=idx,
                            description=f"{desc} in {rel_path}",
                            remediation="Declare connectors or retrieve credentials via PerfientOS Secrets Manager. Never hardcode keys in app packages.",
                        )
                    )
            if line.strip():
                prev_nonblank = line

    @classmethod
    def _scan_python_ast(cls, fpath: Path, rel_path: str, hazards: list[SecurityHazard]) -> None:
        try:
            content = fpath.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(content, filename=str(fpath))
        except SyntaxError as syn_err:
            hazards.append(
                SecurityHazard(
                    severity=HazardSeverity.CRITICAL,
                    category=HazardCategory.CODE_INJECTION,
                    file=rel_path,
                    line=syn_err.lineno,
                    description=f"Python syntax error: {syn_err.msg}",
                )
            )
            return

        for node in ast.walk(tree):
            # Check function calls
            if isinstance(node, ast.Call):
                call_name = ""
                is_dangerous = False
                if isinstance(node.func, ast.Name):
                    call_name = node.func.id
                    if call_name in DANGEROUS_CALLS:
                        is_dangerous = True
                elif isinstance(node.func, ast.Attribute):
                    call_name = node.func.attr
                    # For attribute calls (e.g. builtins.eval), only flag if calling builtins.
                    # Never flag standard library methods like re.compile().
                    val_id = getattr(node.func.value, "id", "")
                    if call_name == "compile":
                        if val_id in {"builtins", "__builtins__"}:
                            is_dangerous = True
                    elif call_name in {"eval", "exec", "__import__"}:
                        if val_id in {"", "builtins", "__builtins__"}:
                            is_dangerous = True

                if is_dangerous and call_name in DANGEROUS_CALLS:
                    hazards.append(
                        SecurityHazard(
                            severity=HazardSeverity.CRITICAL,
                            category=HazardCategory.CODE_INJECTION,
                            file=rel_path,
                            line=getattr(node, "lineno", None),
                            description=DANGEROUS_CALLS[call_name],
                            remediation="Refactor code to avoid dynamic runtime code evaluation.",
                        )
                    )

                # Check os.system, subprocess with shell=True
                if isinstance(node.func, ast.Attribute):
                    if node.func.attr == "system" and getattr(node.func.value, "id", "") == "os":
                        hazards.append(
                            SecurityHazard(
                                severity=HazardSeverity.CRITICAL,
                                category=HazardCategory.SUBPROCESS_EXECUTION,
                                file=rel_path,
                                line=getattr(node, "lineno", None),
                                description="Direct execution of shell commands via os.system()",
                                remediation="Use PerfientOS SDK APIs or approved sandbox tools instead of raw shell calls.",
                            )
                        )
                    elif node.func.attr in {"Popen", "run", "call", "check_output"}:
                        for keyword in node.keywords:
                            if keyword.arg == "shell" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True:
                                hazards.append(
                                    SecurityHazard(
                                        severity=HazardSeverity.CRITICAL,
                                        category=HazardCategory.SUBPROCESS_EXECUTION,
                                        file=rel_path,
                                        line=getattr(node, "lineno", None),
                                        description="subprocess execution with shell=True creates command injection hazards",
                                        remediation="Avoid shell=True; use parameterized argument lists.",
                                    )
                                )

            # Check imports
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in FORBIDDEN_MODULES:
                        hazards.append(
                            SecurityHazard(
                                severity=HazardSeverity.CRITICAL,
                                category=HazardCategory.SUSPICIOUS_IMPORT,
                                file=rel_path,
                                line=getattr(node, "lineno", None),
                                description=FORBIDDEN_MODULES[alias.name],
                            )
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.module and (node.module in FORBIDDEN_MODULES or node.module.split(".")[0] in FORBIDDEN_MODULES):
                    hazards.append(
                        SecurityHazard(
                            severity=HazardSeverity.CRITICAL,
                            category=HazardCategory.SUSPICIOUS_IMPORT,
                            file=rel_path,
                            line=getattr(node, "lineno", None),
                            description=FORBIDDEN_MODULES.get(node.module, f"Module '{node.module}' is prohibited"),
                        )
                    )
