"""
Unit and integration tests for Perfient Watchdog Security Subsystem.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient

# Ensure src/ is on sys.path
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import server
from core.watchdog.audit.audit_logger import audit_logger, redact_secrets
from core.watchdog.audit.event_store import EventStore
from core.watchdog.audit.integrity import compute_event_hash, verify_chain
from core.watchdog.enforcement.cancellation_manager import CancellationManager
from core.watchdog.enforcement.execution_controller import ExecutionController
from core.watchdog.enforcement.policy_engine import PolicyEngine
from core.watchdog.identity.agent_identity import AgentIdentityManager
from core.watchdog.identity.credential_manager import CredentialBroker
from core.watchdog.identity.permission_manager import PermissionManager
from core.watchdog.integrations.registry import FrameworkRegistry
from core.watchdog.monitoring.agent_monitor import AgentMonitor
from core.watchdog.monitoring.execution_monitor import ExecutionMonitor
from core.watchdog.schemas import (
    AgentLifecycleStatus,
    AgentPermissions,
    AuditEvent,
    EventCategory,
    FilesystemScope,
    FindingCategory,
    FindingStatus,
    NetworkScope,
    SecurityFinding,
    SecuritySeverity,
)
from core.watchdog.security.dependency_scanner import DependencyScanner
from core.watchdog.security.risk_engine import RiskEngine
from core.watchdog.security.vulnerability_manager import VulnerabilityManager
from core.watchdog.service import WatchdogService


class TestWatchdogCore(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "test_watchdog.sqlite3")
        self.store = EventStore(self.db_path)
        self.identities = AgentIdentityManager(self.db_path)
        self.perms = PermissionManager(self.identities)
        self.creds = CredentialBroker(self.db_path, master_key="test_secret_key_12345", identity_mgr=self.identities)
        self.exec_mon = ExecutionMonitor()
        self.cancel_mgr = CancellationManager(self.exec_mon, self.identities)
        self.policy = PolicyEngine(self.perms)
        self.controller = ExecutionController(self.policy, self.exec_mon, self.cancel_mgr)
        self.vulns = VulnerabilityManager(self.db_path)
        self.deps = DependencyScanner(self.vulns)
        self.risk = RiskEngine(self.vulns, self.store)
        self.frameworks = FrameworkRegistry(self.db_path)

    def tearDown(self):
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_audit_event_hash_chaining_and_integrity(self):
        """Verify that audit events form an unbroken cryptographic hash chain."""
        evt1 = AuditEvent(
            category=EventCategory.AGENT_LIFECYCLE,
            action_attempted="Register agent test-agent",
            agent_id="test-agent",
        )
        self.store.record_event(evt1)

        evt2 = AuditEvent(
            category=EventCategory.TOOL_INVOCATION,
            action_attempted="Invoke read_file",
            agent_id="test-agent",
            resource_or_tool="read_file",
        )
        self.store.record_event(evt2)

        valid, reason, count = self.store.verify_integrity()
        self.assertTrue(valid)
        self.assertIsNone(reason)
        self.assertEqual(count, 2)

    def test_audit_log_secret_redaction(self):
        """Verify that credentials, API keys, and passwords are automatically redacted."""
        payload = {
            "api_key": "sk-1234567890abcdef1234567890abcdef",
            "password": "SuperSecretPassword123!",
            "normal_field": "public_data",
            "nested": {
                "token": "ghp_1234567890abcdef1234567890abcdef12",
                "auth_header": "Bearer secret_bearer_token_string",
            },
        }
        redacted = redact_secrets(payload)
        self.assertEqual(redacted["api_key"], "[REDACTED]")
        self.assertEqual(redacted["password"], "[REDACTED]")
        self.assertEqual(redacted["normal_field"], "public_data")
        self.assertEqual(redacted["nested"]["token"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["auth_header"], "[REDACTED]")
        # Test regex redaction on arbitrary string content
        self.assertEqual(redact_secrets("Bearer 1234567890abcdef123"), "Bearer [REDACTED TOKEN]")

    def test_agent_identity_lifecycle_and_risk(self):
        """Verify agent registration, status transitions, and deterministic risk score."""
        perms = AgentPermissions(
            tools=["list_files", "read_file"],
            filesystem=FilesystemScope(read=["/data"], write=[]),
        )
        ident = self.identities.register_or_update_identity(
            agent_id="analyst-1",
            name="Analyst Agent",
            permissions=perms,
        )
        self.assertEqual(ident.agent_id, "analyst-1")
        self.assertEqual(ident.status, AgentLifecycleStatus.APPROVED)
        self.assertEqual(ident.risk_score, 0)

        # Update status
        self.identities.set_status("analyst-1", AgentLifecycleStatus.SUSPENDED, reason="Under audit")
        updated = self.identities.get_identity("analyst-1")
        self.assertEqual(updated.status, AgentLifecycleStatus.SUSPENDED)

    def test_permission_enforcement_and_path_traversal_blocking(self):
        """Verify least-privilege tool and filesystem access controls."""
        perms = AgentPermissions(
            tools=["read_file"],
            filesystem=FilesystemScope(read=["/data/public"], write=[]),
        )
        self.identities.register_or_update_identity("agent-locked", "Locked Agent", permissions=perms)

        # 1. Allowed tool
        decision = self.perms.check_tool_access("agent-locked", "read_file")
        self.assertTrue(decision.allowed)

        # 2. Denied tool
        denied_tool = self.perms.check_tool_access("agent-locked", "delete_database")
        self.assertFalse(denied_tool.allowed)
        self.assertEqual(denied_tool.action, "deny")

        # 3. Allowed path
        fs_ok = self.perms.check_filesystem_access("agent-locked", "/data/public/report.pdf", mode="read")
        self.assertTrue(fs_ok.allowed)

        # 4. Denied path outside scope
        fs_denied = self.perms.check_filesystem_access("agent-locked", "/etc/shadow", mode="read")
        self.assertFalse(fs_denied.allowed)

        # 5. Path traversal attempt
        traversal = self.perms.check_filesystem_access("agent-locked", "/data/public/../private/key.pem", mode="read")
        self.assertFalse(traversal.allowed)
        self.assertEqual(traversal.violation_category, "path_traversal")

    def test_credential_broker_ephemeral_leasing(self):
        """Verify credential encryption at rest and scoped ephemeral leasing."""
        self.identities.register_or_update_identity("authed-agent", "Authed Agent")
        self.identities.register_or_update_identity("rogue-agent", "Rogue Agent")

        # Store encrypted secret authorized only for authed-agent
        self.creds.store_credential(
            secret_id="crm_api_key",
            name="CRM Production Key",
            secret_value="top_secret_crm_key_xyz",
            allowed_agents=["authed-agent"],
        )

        # Authed agent receives plaintext with ephemeral lease token
        lease_token, value = self.creds.lease_credential("crm_api_key", agent_id="authed-agent", ttl_seconds=60)
        self.assertIsNotNone(lease_token)
        self.assertEqual(value, "top_secret_crm_key_xyz")

        # Rogue agent is blocked
        rogue_lease, rogue_val = self.creds.lease_credential("crm_api_key", agent_id="rogue-agent")
        self.assertIsNone(rogue_lease)
        self.assertIsNone(rogue_val)

        # Revoking lease
        revoked = self.creds.revoke_lease(lease_token)
        self.assertTrue(revoked)

    def test_execution_monitoring_and_emergency_cancellation(self):
        """Verify active execution monitoring, cooperative cancellation, and emergency stop."""
        self.identities.register_or_update_identity("worker-agent", "Worker Agent")
        exec_record = self.exec_mon.start_execution("worker-agent")

        self.assertEqual(exec_record.status, AgentLifecycleStatus.RUNNING)
        self.assertFalse(exec_record.cancellation_requested)

        # Cancel single execution
        self.cancel_mgr.cancel_execution(exec_record.execution_id, reason="User cancelled request")
        updated_exec = self.exec_mon.get_execution(exec_record.execution_id)
        self.assertTrue(updated_exec.cancellation_requested)
        self.assertEqual(updated_exec.status, AgentLifecycleStatus.CANCELLED)

        # Emergency stop all
        exec2 = self.exec_mon.start_execution("worker-agent")
        res = self.cancel_mgr.emergency_stop_all(user_id="admin", reason="Security anomaly detected")
        self.assertTrue(res["emergency_stop_engaged"])
        self.assertIn(exec2.execution_id, res["cancelled_execution_ids"])
        # Agent is suspended
        agent_stat = self.identities.get_identity("worker-agent")
        self.assertEqual(agent_stat.status, AgentLifecycleStatus.SUSPENDED)

    def test_dependency_scanner_findings(self):
        """Verify dependency scanning against known vulnerable patterns."""
        req_file = Path(self.temp_dir.name) / "requirements.txt"
        req_file.write_text("pyyaml==4.2b1\nrequests==2.31.0\nurllib3==1.26.5\n", encoding="utf-8")

        findings = self.deps.scan_file(target_id="test_app", file_path=req_file)
        self.assertGreaterEqual(len(findings), 1)
        pkg_names = [f.title for f in findings]
        self.assertTrue(any("pyyaml" in t.lower() for t in pkg_names))

    def test_risk_engine_posture_calculation(self):
        """Verify deterministic calculation of security posture score."""
        posture_initial = self.risk.calculate_posture()
        self.assertEqual(posture_initial["overall_score"], 100)
        self.assertEqual(posture_initial["posture_rating"], "EXCELLENT")

        # Inject a critical finding
        crit_finding = SecurityFinding(
            scan_id="s1",
            scanner_name="TestScanner",
            rule_id="r1",
            target_id="test_app",
            category=FindingCategory.CODE_INJECTION,
            severity=SecuritySeverity.CRITICAL,
            title="Critical Code Injection",
            description="eval() usage detected",
            status=FindingStatus.OPEN,
        )
        self.vulns.record_finding(crit_finding)

        posture_after = self.risk.calculate_posture()
        # 100 - 25 = 75
        self.assertEqual(posture_after["overall_score"], 75)
        self.assertEqual(posture_after["posture_rating"], "GOOD")

    def test_framework_registry_and_isolated_execution(self):
        """Verify listing and executing external security frameworks."""
        frameworks = self.frameworks.list_frameworks()
        self.assertGreaterEqual(len(frameworks), 5)
        fw_ids = {f.id for f in frameworks}
        self.assertIn("nvidia-garak", fw_ids)
        self.assertIn("microsoft-pyrit", fw_ids)
        self.assertIn("owasp-agentic-ai", fw_ids)

        findings = self.frameworks.run_framework("nvidia-garak", target_id="analyst-agent")
        self.assertGreaterEqual(len(findings), 1)
        self.assertEqual(findings[0].category, FindingCategory.PROMPT_INJECTION)


class TestWatchdogAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def test_api_watchdog_overview(self):
        """Verify GET /api/watchdog/overview returns platform security posture and status."""
        res = self.client.get("/api/watchdog/overview")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "operational")
        self.assertEqual(data["subsystem"], "Perfient Watchdog")
        self.assertIn("posture", data)
        self.assertIn("overall_score", data["posture"])

    def test_api_watchdog_agents_list(self):
        """Verify GET /api/watchdog/agents returns synchronized agents."""
        res = self.client.get("/api/watchdog/agents")
        self.assertEqual(res.status_code, 200)
        agents = res.json()
        self.assertIsInstance(agents, list)
        self.assertGreaterEqual(len(agents), 1)
        agent_ids = {a["agent_id"] for a in agents}
        self.assertIn("general", agent_ids)

    def test_api_watchdog_audit_logs_and_verification(self):
        """Verify GET /api/watchdog/logs and cryptographic verification."""
        res_logs = self.client.get("/api/watchdog/logs?limit=10")
        self.assertEqual(res_logs.status_code, 200)
        log_data = res_logs.json()
        self.assertIn("events", log_data)

        res_verify = self.client.get("/api/watchdog/logs/verify")
        self.assertEqual(res_verify.status_code, 200)
        verify_data = res_verify.json()
        self.assertTrue(verify_data["valid"])
        self.assertTrue(verify_data["tamper_evident"])

    def test_api_watchdog_frameworks(self):
        """Verify GET /api/watchdog/frameworks returns external security frameworks."""
        res = self.client.get("/api/watchdog/frameworks")
        self.assertEqual(res.status_code, 200)
        frameworks = res.json()
        self.assertGreaterEqual(len(frameworks), 4)

    def test_api_watchdog_emergency_stop(self):
        """Verify POST /api/watchdog/emergency-stop executes successfully."""
        res = self.client.post("/api/watchdog/emergency-stop", json={"reason": "Automated security unit test"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["emergency_stop_engaged"])


if __name__ == "__main__":
    unittest.main()
