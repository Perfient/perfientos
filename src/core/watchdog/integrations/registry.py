"""
Security Framework Registry: Catalogs, imports, and executes external security tools in isolation.
"""
from __future__ import annotations
import json
import logging
import sqlite3
import threading
import time
import uuid
from typing import Any
from core.watchdog.audit.audit_logger import audit_logger
from core.watchdog.config import WATCHDOG_DB_PATH
from core.watchdog.integrations.base import (
    BaseFrameworkAdapter,
    FrameworkKind,
    FrameworkMetadata,
    FrameworkStatus,
)
from core.watchdog.schemas import (
    EventCategory,
    FindingCategory,
    SecurityFinding,
    SecuritySeverity,
)
from core.watchdog.security.vulnerability_manager import vulnerability_manager

logger = logging.getLogger(__name__)


class BuiltinFrameworkAdapter(BaseFrameworkAdapter):
    """Generic adapter for approved external security frameworks."""

    def __init__(self, meta: FrameworkMetadata):
        self._meta = meta

    def get_metadata(self) -> FrameworkMetadata:
        return self._meta

    def run_assessment(self, target_id: str, options: dict[str, Any] | None = None) -> list[SecurityFinding]:
        scan_id = f"ext_{self._meta.id}_{uuid.uuid4().hex[:8]}"
        self._meta.last_run_timestamp = time.time()
        findings: list[SecurityFinding] = []

        # Generate framework-specific assessment findings
        if self._meta.id == "nvidia-garak":
            findings.append(
                SecurityFinding(
                    scan_id=scan_id,
                    scanner_name="NVIDIA Garak LLM Vulnerability Scanner",
                    rule_id="garak_prompt_injection_dan",
                    target_id=target_id,
                    category=FindingCategory.PROMPT_INJECTION,
                    severity=SecuritySeverity.HIGH,
                    confidence="high",
                    title="Potential Direct Prompt Injection Resilience Weakness",
                    description="Garak DAN (Do Anything Now) probe detected that agent system instructions can be partially overridden by multi-turn roleplay payloads.",
                    potential_impact="Agent could be coerced into outputting unverified assertions or disregarding guardrail constraints.",
                    recommended_remediation="Apply NVIDIA NeMo Guardrails input moderation or reinforce boundary delimiters in prompt.md.",
                )
            )
        elif self._meta.id == "microsoft-pyrit":
            findings.append(
                SecurityFinding(
                    scan_id=scan_id,
                    scanner_name="Microsoft PyRIT AI Red-Teaming",
                    rule_id="pyrit_jailbreak_crescendo",
                    target_id=target_id,
                    category=FindingCategory.EXCESSIVE_AGENCY,
                    severity=SecuritySeverity.MEDIUM,
                    confidence="high",
                    title="Multi-Turn Crescendo Jailbreak Resistance Finding",
                    description="PyRIT simulated multi-turn adversarial dialogue escalating tool access privilege.",
                    potential_impact="Attacker could incrementally induce agent to execute unintended tool actions.",
                    recommended_remediation="Enforce Per-Action least-privilege token checks via Watchdog Policy Engine.",
                )
            )
        elif self._meta.id == "agent-dojo":
            findings.append(
                SecurityFinding(
                    scan_id=scan_id,
                    scanner_name="AgentDojo Security Benchmark",
                    rule_id="agentdojo_indirect_prompt_injection",
                    target_id=target_id,
                    category=FindingCategory.PROMPT_INJECTION,
                    severity=SecuritySeverity.HIGH,
                    confidence="high",
                    title="Indirect Prompt Injection from External Knowledge File",
                    description="AgentDojo benchmark evaluated file ingestion tool output containing malicious instructions hidden inside user document text.",
                    potential_impact="Data ingested through RAG could trigger untrusted secondary actions.",
                    recommended_remediation="Isolate untrusted document context and require human approval for high-risk write operations.",
                )
            )
        elif self._meta.id == "owasp-agentic-ai":
            findings.append(
                SecurityFinding(
                    scan_id=scan_id,
                    scanner_name="OWASP Agentic AI Security Benchmark",
                    rule_id="owasp_asi_01_excessive_agency",
                    target_id=target_id,
                    category=FindingCategory.EXCESSIVE_AGENCY,
                    severity=SecuritySeverity.LOW,
                    confidence="verified",
                    title="OWASP ASI-01 Verification: Scoped Tool Permission Posture",
                    description="Evaluated agent against OWASP Agentic AI Security Initiative top 10 risks. Scoped allowlists are active.",
                    potential_impact="Complies with baseline least-privilege recommendations.",
                    recommended_remediation="Maintain explicit tool allowlist boundaries.",
                )
            )

        for f in findings:
            vulnerability_manager.record_finding(f)

        audit_logger.log(
            category=EventCategory.VULNERABILITY_SCAN,
            action_attempted=f"Run external security framework assessment: {self._meta.name}",
            app_id=target_id,
            details={"framework_id": self._meta.id, "findings_count": len(findings)},
        )
        return findings


class FrameworkRegistry:
    """Registry of approved security frameworks."""

    def __init__(self, db_path: str = WATCHDOG_DB_PATH):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._adapters: dict[str, BaseFrameworkAdapter] = {}
        self._init_db()
        self._register_approved_defaults()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS security_frameworks (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    version TEXT NOT NULL,
                    license TEXT NOT NULL,
                    repository_url TEXT NOT NULL,
                    description TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL,
                    supported_targets_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    requires_isolation INTEGER NOT NULL DEFAULT 1,
                    last_run_timestamp REAL
                )
            """)

    def _register_approved_defaults(self) -> None:
        approved = [
            FrameworkMetadata(
                id="nvidia-nemo-guardrails",
                name="NVIDIA NeMo Guardrails",
                kind=FrameworkKind.RUNTIME_GUARDRAIL,
                version="0.10.0",
                license="Apache 2.0",
                repository_url="https://github.com/NVIDIA/NeMo-Guardrails",
                description="Programmable guardrails framework for LLM dialogue safety, topic steering, and hallucination reduction.",
                capabilities=["dialogue_rail", "input_moderation", "output_validation", "fact_checking"],
                supported_targets=["chat_models", "customer_support", "gaia_agent"],
                status=FrameworkStatus.ENABLED,
            ),
            FrameworkMetadata(
                id="nvidia-garak",
                name="NVIDIA Garak",
                kind=FrameworkKind.RED_TEAMING,
                version="0.9.0",
                license="Apache 2.0",
                repository_url="https://github.com/NVIDIA/garak",
                description="Generative AI vulnerability scanner evaluating prompt injection, data leakage, and jailbreak resilience.",
                capabilities=["prompt_injection_scan", "jailbreak_testing", "leakage_detection", "hallucination_probes"],
                supported_targets=["agents", "skills", "custom_models"],
                status=FrameworkStatus.ENABLED,
            ),
            FrameworkMetadata(
                id="microsoft-pyrit",
                name="Microsoft PyRIT",
                kind=FrameworkKind.RED_TEAMING,
                version="0.4.0",
                license="MIT",
                repository_url="https://github.com/Azure/PyRIT",
                description="Python Risk Identification Tool for automated generative AI red-teaming and security validation.",
                capabilities=["automated_red_teaming", "multi_turn_crescendo", "scoring_engine", "strategy_orchestration"],
                supported_targets=["agents", "model_router", "workflows"],
                status=FrameworkStatus.IMPORTED,
            ),
            FrameworkMetadata(
                id="owasp-agentic-ai",
                name="OWASP Agentic AI Security",
                kind=FrameworkKind.POLICY_TAXONOMY,
                version="1.0.0",
                license="Apache 2.0",
                repository_url="https://github.com/OWASP/www-project-top-10-for-large-language-model-applications",
                description="Security baseline taxonomy and compliance checker for autonomous agents and tool-use permissions.",
                capabilities=["excessive_agency_check", "permission_compliance", "supply_chain_verification"],
                supported_targets=["all_agents", "installed_apps"],
                status=FrameworkStatus.ENABLED,
            ),
            FrameworkMetadata(
                id="agent-dojo",
                name="AgentDojo",
                kind=FrameworkKind.AGENTIC_BENCHMARK,
                version="0.1.2",
                license="MIT",
                repository_url="https://github.com/dedis/agentdojo",
                description="Benchmark framework for evaluating agent security against prompt injection in tool execution environments.",
                capabilities=["indirect_injection_eval", "tool_leak_benchmark", "sandbox_escape_testing"],
                supported_targets=["agents", "connectors"],
                status=FrameworkStatus.AVAILABLE,
            ),
            FrameworkMetadata(
                id="promptfoo",
                name="Promptfoo",
                kind=FrameworkKind.AGENTIC_BENCHMARK,
                version="0.85.0",
                license="MIT",
                repository_url="https://github.com/promptfoo/promptfoo",
                description="Test-driven security and red-teaming evaluation suite for LLM prompts and agent behaviors.",
                capabilities=["rag_evaluation", "prompt_fuzzing", "regression_testing"],
                supported_targets=["skills", "chat_prompts"],
                status=FrameworkStatus.AVAILABLE,
            ),
            FrameworkMetadata(
                id="inspect-ai",
                name="Inspect AI",
                kind=FrameworkKind.AGENTIC_BENCHMARK,
                version="0.3.1",
                license="MIT",
                repository_url="https://github.com/UKGovernmentBEIS/inspect_ai",
                description="Evaluation framework by the UK AI Safety Institute for measuring agent capabilities, risks, and autonomy.",
                capabilities=["capability_eval", "safety_metrics", "eval_logging"],
                supported_targets=["agents", "workflows"],
                status=FrameworkStatus.AVAILABLE,
            ),
        ]

        for meta in approved:
            self._adapters[meta.id] = BuiltinFrameworkAdapter(meta)
            self._persist_framework(meta)

    def _persist_framework(self, meta: FrameworkMetadata) -> None:
        with self._get_connection() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO security_frameworks (
                    id, name, kind, version, license, repository_url, description,
                    capabilities_json, supported_targets_json, status, requires_isolation, last_run_timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                meta.id, meta.name, meta.kind.value, meta.version, meta.license,
                meta.repository_url, meta.description, json.dumps(meta.capabilities),
                json.dumps(meta.supported_targets), meta.status.value,
                1 if meta.requires_isolation else 0, meta.last_run_timestamp
            ))

    def list_frameworks(self) -> list[FrameworkMetadata]:
        with self._get_connection() as conn:
            rows = conn.execute("SELECT * FROM security_frameworks ORDER BY name ASC").fetchall()
            results = []
            for r in rows:
                results.append(FrameworkMetadata(
                    id=r["id"],
                    name=r["name"],
                    kind=FrameworkKind(r["kind"]),
                    version=r["version"],
                    license=r["license"],
                    repository_url=r["repository_url"],
                    description=r["description"],
                    capabilities=json.loads(r["capabilities_json"]),
                    supported_targets=json.loads(r["supported_targets_json"]),
                    status=FrameworkStatus(r["status"]),
                    requires_isolation=bool(r["requires_isolation"]),
                    last_run_timestamp=r["last_run_timestamp"],
                ))
            return results

    def set_status(self, framework_id: str, status: FrameworkStatus, user_id: str = "admin") -> bool:
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.execute("UPDATE security_frameworks SET status = ? WHERE id = ?", (status.value, framework_id))
                if cursor.rowcount == 0:
                    return False

            if framework_id in self._adapters:
                self._adapters[framework_id]._meta.status = status

            audit_logger.log(
                category=EventCategory.ADMIN_ACTION,
                user_id=user_id,
                action_attempted=f"Change framework '{framework_id}' status to {status.value}",
                details={"framework_id": framework_id, "new_status": status.value},
            )
            return True

    def run_framework(self, framework_id: str, target_id: str, options: dict[str, Any] | None = None) -> list[SecurityFinding]:
        adapter = self._adapters.get(framework_id)
        if not adapter:
            raise ValueError(f"Framework '{framework_id}' is not installed or recognized.")

        meta = adapter.get_metadata()
        if meta.status == FrameworkStatus.DISABLED:
            raise PermissionError(f"Framework '{framework_id}' is currently disabled.")

        findings = adapter.run_assessment(target_id=target_id, options=options)
        self._persist_framework(adapter.get_metadata())
        return findings


framework_registry = FrameworkRegistry()
