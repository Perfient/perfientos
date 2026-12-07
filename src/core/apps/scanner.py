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
    (re.compile(r"AKIA[0-9A-Z]{16}"), "Hardcoded AWS Access Key ID detected"),
    (re.compile(r"""(?i)(?:api[_-]?key|secret|password|token)\s*=\s*['"][a-zA-Z0-9_\-\.\/]{16,}['"]"""), "Possible hardcoded credential or token assignment"),
    (re.compile(r"""ghp_[a-zA-Z0-9]{36}"""), "Hardcoded GitHub Personal Access Token detected"),
    (re.compile(r"""eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}"""), "Hardcoded JWT Token detected"),
]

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
    def scan_package(cls, package_dir: Path) -> SecurityScanReport:
        hazards: list[SecurityHazard] = []
        verified_caps: list[str] = []
        scanned_count = 0

        # 1. Check required manifests
        manifest_file = package_dir / "perfient.yaml"
        permissions_file = package_dir / "permissions.yaml"

        if not manifest_file.is_file():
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

        # Parse perfient.yaml
        try:
            manifest_data = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
            manifest = AppManifest.model_validate(manifest_data)
            verified_caps.append(f"manifest:{manifest.id}:{manifest.version}")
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
        for root, dirs, files in os.walk(package_dir):
            # Ignore __pycache__, .git
            dirs[:] = [d for d in dirs if d not in {"__pycache__", ".git", ".pytest_cache", "node_modules"}]
            for fname in files:
                fpath = Path(root) / fname
                rel_path = fpath.relative_to(package_dir).as_posix()
                scanned_count += 1

                # Check secret patterns & path traversal in text files
                ext = fpath.suffix.lower()
                if ext in {".py", ".yaml", ".yml", ".json", ".md", ".js", ".html", ".css", ".sh", ".env", ".toml"}:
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

        for idx, line in enumerate(lines, start=1):
            # Check forbidden path references
            for forbidden in FORBIDDEN_PATH_SUBSTRINGS:
                if forbidden in line:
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

            # Check hardcoded secrets
            for pattern, desc in SECRET_PATTERNS:
                if pattern.search(line):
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
