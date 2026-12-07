"""
Dependency & Supply Chain Security Scanner for Perfient Watchdog.
"""
from __future__ import annotations
import logging
import re
import uuid
from pathlib import Path
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.schemas import (
    EventCategory,
    FindingCategory,
    SecurityFinding,
    SecuritySeverity,
)
from core.watchdog.security.vulnerability_manager import vulnerability_manager

logger = logging.getLogger(__name__)

# Known vulnerable package versions / patterns for fast offline checks
KNOWN_VULNERABILITIES = [
    ("requests", re.compile(r"^2\.(?:[0-9]|1[0-9]|2[0-5])\."), "CVE-2023-32681: Outdated requests session leak", SecuritySeverity.MEDIUM),
    ("urllib3", re.compile(r"^1\.26\.(?:[0-9]|1[0-4])\b"), "CVE-2023-45803: urllib3 request body leak", SecuritySeverity.HIGH),
    ("cryptography", re.compile(r"^[0-3][0-9]\."), "Outdated cryptography release susceptible to timing attacks", SecuritySeverity.HIGH),
    ("pyyaml", re.compile(r"^[0-4]\."), "PyYAML < 5.1 vulnerable to arbitrary code execution via yaml.load", SecuritySeverity.CRITICAL),
    ("jinja2", re.compile(r"^2\."), "Outdated Jinja2 < 3.0 susceptible to template sandbox escape", SecuritySeverity.HIGH),
    ("pillow", re.compile(r"^[0-8]\."), "Outdated Pillow susceptible to arbitrary code execution buffer overflow", SecuritySeverity.CRITICAL),
]


class DependencyScanner:
    """Scans requirements files and manifests for vulnerable libraries and supply chain risks."""

    def __init__(self, vuln_mgr=vulnerability_manager):
        self.vuln_mgr = vuln_mgr

    def scan_file(self, target_id: str, file_path: Path) -> list[SecurityFinding]:
        if not file_path.is_file():
            return []

        scan_id = f"dep_{uuid.uuid4().hex[:10]}"
        findings = []
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return []

        lines = content.splitlines()
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue

            for pkg_name, ver_pattern, desc, severity in KNOWN_VULNERABILITIES:
                # Match pip requirements: pkg==ver, pkg>=ver
                m = re.match(rf"^{pkg_name}\s*[=><~]+\s*([0-9a-zA-Z\.\-]+)", stripped, re.IGNORECASE)
                if m:
                    version_str = m.group(1)
                    if ver_pattern.search(version_str):
                        finding = SecurityFinding(
                            scan_id=scan_id,
                            scanner_name="DependencyScanner",
                            rule_id=f"dep_{pkg_name}_vulnerable",
                            target_id=target_id,
                            category=FindingCategory.DEPENDENCY_VULNERABILITY,
                            severity=severity,
                            confidence="high",
                            title=f"Vulnerable Dependency: {pkg_name} {version_str}",
                            description=f"{desc} (found {stripped})",
                            file_location=file_path.name,
                            line_number=idx,
                            potential_impact="Exposes the host or agent container to known CVE vulnerabilities.",
                            recommended_remediation=f"Upgrade '{pkg_name}' to the latest patched stable version.",
                        )
                        self.vuln_mgr.record_finding(finding)
                        findings.append(finding)

        audit_logger.log(
            category=EventCategory.VULNERABILITY_SCAN,
            action_attempted="Execute dependency scan",
            app_id=target_id,
            details={"file": file_path.name, "findings_count": len(findings)},
        )
        return findings


dependency_scanner = DependencyScanner()
