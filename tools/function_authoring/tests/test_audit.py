import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit import audit


class AuditTests(unittest.TestCase):
    def make_repo(self, root, source="parameters.json"):
        registry = root / "release/ros1-business-blocks/block_registry.json"
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps({"blocks": [{"id": "P1", "block_id": "example.pick",
            "profile_source": source, "profile_sha256": "0"*64, "physical_start_enabled": False}]}))
        catalog = root / "docs/demo-handbook/catalog.json"
        catalog.parent.mkdir(parents=True)
        catalog.write_text(json.dumps({"entries": [{"native_code": "EXAMPLE", "evidence_paths": ["absent.json"]}]}))
        (root / "parameters.json").write_text("{}")

    def test_hash_mismatch_and_missing_proof_not_promoted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); self.make_repo(root)
            result = audit(root)
            self.assertEqual(result["blocks"][0]["source"]["state"], "HASH_MISMATCH")
            self.assertEqual(result["handbook"][0]["evidence_files"][0]["state"], "MISSING_LOCAL")
            self.assertFalse(result["readiness_inferred"])
            self.assertFalse(result["site_contacted"])
            self.assertEqual(result, audit(root))

    def test_outside_path_and_symlink_not_read(self):
        for unsafe in ("../secret", "/etc/passwd", "link.json"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); self.make_repo(root, unsafe)
                if unsafe == "link.json": (root / unsafe).symlink_to(root / "parameters.json")
                result = audit(root)
                self.assertEqual(result["blocks"][0]["source"]["state"], "UNREADABLE_OR_UNSAFE")

    def test_duplicate_nonfinite_and_malformed_registry_rejected(self):
        for raw in ('{"blocks":[],"blocks":[]}', '{"blocks":[],"bad":1e999}',
                    '{"blocks":[null]}', '[]'):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); self.make_repo(root)
                (root / "release/ros1-business-blocks/block_registry.json").write_text(raw)
                with self.assertRaises(ValueError): audit(root)


if __name__ == "__main__":
    unittest.main()
