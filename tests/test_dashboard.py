"""
Unit and integration tests for PerfientOS Executive Dashboard API.
"""
import os
import sys
import unittest
from fastapi.testclient import TestClient

# Ensure src/ is on sys.path
SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import server


class TestDashboardAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(server.app)

    def test_dashboard_overview_metrics(self):
        """Verify GET /api/dashboard/overview returns platform, stats, resources, and runtime."""
        res = self.client.get("/api/dashboard/overview")
        self.assertEqual(res.status_code, 200)
        data = res.json()

        # Platform branding
        self.assertEqual(data.get("status"), "operational")
        self.assertEqual(data["platform"]["name"], "PerfientOS")
        self.assertIn("Private AI", data["platform"]["tagline"])

        # Core statistics
        stats = data.get("stats", {})
        self.assertIn("agents_count", stats)
        self.assertGreaterEqual(stats["agents_count"], 1)
        self.assertIn("workflows_count", stats)
        self.assertIn("pending_approvals_count", stats)

        # AI Runtime
        ai_runtime = data.get("ai_runtime", {})
        self.assertIn("model", ai_runtime)
        self.assertIn("status", ai_runtime)

        # Resources
        resources = data.get("resources", {})
        self.assertIn("disk", resources)

        # Agent listings (only installed, non-app agents per src/routers/dashboard.py)
        agents = data.get("agents", [])
        agent_ids = {a["id"] for a in agents}
        self.assertIn("general", agent_ids)
        self.assertIn("research-analyst", agent_ids)
        self.assertIn("devops-assistant", agent_ids)
        self.assertNotIn("business-analyst", agent_ids)
        self.assertNotIn("coding", agent_ids)


if __name__ == "__main__":
    unittest.main()
