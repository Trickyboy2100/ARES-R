import copy
import json
import math
from pathlib import Path
import sys
import unittest

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT))
from pose_preview import preview


class PosePreviewTests(unittest.TestCase):
    def sample(self, name="tcp_target"):
        return json.loads((KIT / "examples" / (name + ".json")).read_text())

    def assertPoint(self, result, point):
        for a, b in zip(result["goal_body_pose"]["translation_m"], point):
            self.assertAlmostEqual(a, b, places=12)

    def test_tcp_target_not_compensated_twice(self):
        data = self.sample()
        original = copy.deepcopy(data)
        result = preview(data)
        self.assertPoint(result, [.405, -.2, .893])
        self.assertEqual(data, original)
        self.assertFalse(result["physical_execution"])
        self.assertFalse(result["collision_checked"])
        with self.assertRaisesRegex(ValueError, "DOUBLE_COMPENSATION"):
            preview(self.sample("wrong_double_compensation"))

    def test_object_grasp_transforms_once(self):
        self.assertPoint(preview(self.sample("object_reference")), [.405, -.2, .993])

    def test_fixture_requires_payload_relation_inverse(self):
        data = self.sample("fixture_reference")
        self.assertPoint(preview(data), [.4, -.1, .87])
        data.pop("held")
        with self.assertRaisesRegex(ValueError, "REQUIRES_SLOT_SEATING_HELD"):
            preview(data)

    def test_body_and_tcp_translation_differ_after_rotation(self):
        data = self.sample()
        data["observation"]["rpy_rad"] = [0, 0, math.pi/2]
        data["offset"] = dict(frame="BODY", translation_m=[.02, 0, 0], rpy_rad=[0, 0, 0])
        self.assertPoint(preview(data), [.42, -.2, .9])
        data["offset"]["frame"] = "TCP"
        self.assertPoint(preview(data), [.4, -.18, .9])

    def test_body_rotation_is_around_tcp_not_body_origin(self):
        data = self.sample()
        data["offset"] = dict(frame="BODY", translation_m=[0, 0, 0], rpy_rad=[0, 0, math.pi/2])
        result = preview(data)
        self.assertPoint(result, [.4, -.2, .9])
        self.assertAlmostEqual(result["goal_body_pose"]["frame_axes_in_body"]["X"][1], 1.)

    def test_flipped_payload_requires_different_target(self):
        data = self.sample("fixture_reference")
        normal = preview(data)
        data["held"]["rpy_rad"] = [math.pi, 0, 0]
        flipped = preview(data)
        self.assertNotEqual(normal["goal_body_pose"], flipped["goal_body_pose"])
        self.assertPoint(flipped, [.4, -.1, 1.03])

    def test_unknown_semantics_units_frame_and_fields_rejected(self):
        for change in ({"pose_kind": "guess"}, {"execution_enabled": True}, {"schema_version": True}):
            data = self.sample(); data.update(change)
            with self.assertRaises(ValueError): preview(data)
        for key, value in (("frame", "CAMERA"), ("units", "mm_deg")):
            data = self.sample(); data["observation"][key] = value
            with self.assertRaises(ValueError): preview(data)

    def test_nonfinite_bool_null_and_wrong_length_rejected(self):
        for vector in ([float("nan"), 0, 0], [float("inf"), 0, 0], [10**1000, 0, 0], [True, 0, 0], None, [0, 0]):
            data = self.sample(); data["observation"]["translation_m"] = vector
            with self.assertRaises(ValueError): preview(data)

    def test_body_increment_overflow_rejected_by_python_api(self):
        data = self.sample()
        data["observation"]["translation_m"] = [1e308, 0., 0.]
        data["offset"] = dict(frame="BODY", translation_m=[1e308, 0., 0.], rpy_rad=[0., 0., math.pi])
        with self.assertRaisesRegex(ValueError, "NONFINITE_TRANSFORM_RESULT"):
            preview(data)


if __name__ == "__main__":
    unittest.main()
