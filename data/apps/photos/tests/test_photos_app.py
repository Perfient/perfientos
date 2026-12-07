import unittest
from pathlib import Path
import yaml

class TestPhotosApp(unittest.TestCase):
    def setUp(self):
        self.app_dir = Path(__file__).resolve().parent.parent

    def test_manifest(self):
        m = yaml.safe_load((self.app_dir / "perfient.yaml").read_text(encoding="utf-8"))
        self.assertEqual(m["id"], "photos")
        self.assertTrue((self.app_dir / "agents" / "visual-cataloger" / "agent.yaml").is_file())

if __name__ == "__main__":
    unittest.main()
