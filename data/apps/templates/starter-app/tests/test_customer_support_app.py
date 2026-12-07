"""
Unit tests for Customer Support App Package.
"""
import unittest
from pathlib import Path
import yaml


class TestCustomerSupportApp(unittest.TestCase):
    def setUp(self):
        self.app_dir = Path(__file__).resolve().parent.parent

    def test_manifest_structure(self):
        manifest_file = self.app_dir / "perfient.yaml"
        self.assertTrue(manifest_file.is_file())
        data = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
        self.assertEqual(data["id"], "customer-support")
        self.assertEqual(data["version"], "1.0.0")

    def test_permissions_declaration(self):
        perms_file = self.app_dir / "permissions.yaml"
        self.assertTrue(perms_file.is_file())
        perms = yaml.safe_load(perms_file.read_text(encoding="utf-8"))
        self.assertIn("storage", perms)
        self.assertIn("models", perms)

    def test_agent_and_skills_exist(self):
        agent_yaml = self.app_dir / "agents" / "support-specialist" / "agent.yaml"
        self.assertTrue(agent_yaml.is_file())
        skills_dir = self.app_dir / "skills"
        self.assertTrue(len(list(skills_dir.glob("*.md"))) >= 3)


if __name__ == "__main__":
    unittest.main()
