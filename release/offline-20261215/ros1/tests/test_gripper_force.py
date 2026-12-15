"""No ROS, HTTP, or serial I/O."""
import importlib.util
import json
import unittest
from unittest.mock import patch
from pathlib import Path

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gripper_force", root / "gripper_force.py")
force = importlib.util.module_from_spec(spec)
spec.loader.exec_module(force)


class Fixture:
    def __init__(self, fail=None):
        self.fail = fail
        self.raw = dict(right=100, left=100)
        self.calls = []

    def __call__(self, body):
        self.calls.append(body)
        arm, op = body["arm"], body["operation"]
        assert op in ("read_force", "set_force")
        ans = dict(arm=arm, operation=op, state="SUCCEEDED", motion_sent=False)
        if op == "set_force":
            assert body["authorization"] == "SET MANUAL GRIPPER FORCE"
            self.raw[arm] = body["force_raw"]
            ans.update(target_reached=True, target_force_raw=self.raw[arm], force_write="ACKNOWLEDGED")
        ans["force_setting_raw"] = self.raw[arm]
        if self.fail:
            self.fail(len(self.calls), ans)
        return ans

    def writes(self):
        return [r["arm"] for r in self.calls if r["operation"] == "set_force"]


class ForceTests(unittest.TestCase):
    def test_config(self):
        with patch.object(force, 'CONFIG') as cfg:
            cfg.read_text.return_value = json.dumps({'force_raw': 500})
            self.assertEqual(force.target_from(json.loads(force.CONFIG.read_text())), 500)
        for value in (100, 500, 1000):
            self.assertEqual(value, force.target_from({"force_raw": value}))
        for bad in (True, 99, 1001, 100.0, "1000", None):
            with self.assertRaises(ValueError):
                force.target_from({"force_raw": bad})

    def test_unchanged(self):
        device = Fixture()
        self.assertEqual(force.sync(1000, True, device), dict(right=1000, left=1000))
        force.sync(1000, True, device)
        self.assertEqual(device.writes(), ["right", "left"])
        self.assertEqual(len(device.calls), 8)

    def test_read_only(self):
        device = Fixture()
        self.assertEqual(force.sync(1000, False, device), device.raw)
        self.assertEqual(device.writes(), [])

    def test_one_side(self):
        device = Fixture()
        device.raw["right"] = 1000
        force.sync(1000, True, device)
        self.assertEqual(device.writes(), ["left"])

    def test_busy_or_lost_reply(self):
        for index in range(1, 7):
            def fault(n, reply):
                if n == index:
                    raise TimeoutError("busy or missing ACK")
            device = Fixture(fault)
            with self.assertRaises(RuntimeError):
                force.sync(1000, True, device)
            self.assertEqual(len(device.calls), index)
            self.assertEqual(device.writes(), ["right", "left"][:max(0, index-2)])

    def test_bad_receipts(self):
        for index, change in [(1, dict(arm="left")), (2, dict(force_setting_raw=True)),
                              (3, dict(target_reached=1)), (3, dict(force_write="UNKNOWN")),
                              (4, dict(state="FORCE_READBACK_MISMATCH")),
                              (5, dict(force_setting_raw=100)), (6, dict(motion_sent=True))]:
            device = Fixture(lambda n, reply: reply.update(change) if n == index else None)
            with self.assertRaises(RuntimeError):
                force.sync(1000, True, device)
            self.assertEqual(len(device.calls), index)


if __name__ == "__main__":
    unittest.main()
