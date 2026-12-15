import math
import unittest

from ares_r.adapters.epic import EpicClient
from ares_r.adapters.epic_profiles import EpicTaskProfile
from ares_r.manipulation.concrete_workcell import (
    WORKFLOWS, match_u_group, next_stage, u_lift_target, v_grasp_pair, v_place_waypoints,
    validate_dual_motion_timing,
)
from ares_r.models import DetectionResult


PROFILE = EpicTaskProfile("id14-test", "right", "pick", "320,2,14,1,1,0", 1, 2, 14,
                          "right_base", "mm", "deg", "ZYX", "TCP_+Z", "dry-tool", "dry-calibration")
HORIZONTAL_TCP = ((0, 0, 1, .7), (-1, 0, 0, -.2), (0, -1, 0, 1.), (0, 0, 0, 1))


def result(identifier, object_count, centers_mm):
    header = [320, 0, len(centers_mm), object_count, len(centers_mm), 2, 14, 0, 0, 0, 0, 0]
    values = header + [value for x in centers_mm for value in (x,50,800,0,0,0)]
    raw = ",".join(map(str, values))
    return EpicClient.__new__(EpicClient)._parse_pose(raw, "pick", identifier, PROFILE)


class ConcreteWorkcellTests(unittest.TestCase):
    def verify_group(self, frames, expected, events):
        stream = iter(frames)
        return match_u_group(lambda _: next(stream), profile=PROFILE, expected_count=expected,
                             maximum_attempts=len(frames), timeout_s=30, min_center_spacing_m=.02,
                             audit=events.append, check_cancelled=lambda: None)

    def test_exact_count_from_latest_capture(self):
        events = []
        samples = [result("only-two", 2, [560, 630]),
                   DetectionResult(False, "camera", "pick", raw_response="000,3020"),
                   result("matching",3,[530, 590, 650])]
        self.assertIs(self.verify_group(samples, 3, events), samples[2])
        self.assertEqual([event["code"] for event in events],
                         ["U_ID14_COUNT_MISMATCH", "U_ID14_CAPTURE_RETRYABLE", "U_ID14_COUNT_CONFIRMED"])

    def test_only_pose_rows_with_distinct_centers_count(self):
        events = []
        fake_three = result("duplicate", 3, [550, 551, 620])
        correct = result("different", 3, [550, 610, 670])
        self.assertIs(self.verify_group([fake_three, correct], 3, events), correct)
        self.assertEqual(events[0]["code"], "U_ID14_POSES_NOT_DISTINCT")
        with self.assertRaisesRegex(RuntimeError, "POSE_MAPPING_UNVERIFIED"):
            self.verify_group([result("single-row", 3, [560])], 3, [])

    def test_mismatch_never_accepts_three_when_two_requested(self):
        with self.assertRaisesRegex(TimeoutError, "EXPECTED_COUNT_NOT_REACHED"):
            self.verify_group([result("extra", 3, [510, 570, 630])], 2, [])
        with self.assertRaisesRegex(RuntimeError, "STALE_CAPTURE"):
            self.verify_group([result("same-id", 2, [520,580]),
                               result("same-id", 3, [520,580,640])], 3, [])

    def test_deadline_checked_after_capture(self):
        times = iter((1, 1, 32))
        events = []
        with self.assertRaises(TimeoutError):
            match_u_group(lambda _: result("late", 1, [580]), profile=PROFILE, expected_count=1,
                          maximum_attempts=2, timeout_s=30, min_center_spacing_m=.02,
                          audit=events.append, check_cancelled=lambda: None, clock=lambda: next(times))
        self.assertEqual(events[0]["code"], "U_ID14_CAPTURE_DEADLINE")

    def test_vertical_lift_preserves_attitude(self):
        lifted = u_lift_target(HORIZONTAL_TCP)
        self.assertEqual(lifted[:2], HORIZONTAL_TCP[:2])
        self.assertEqual(lifted[2][:3], HORIZONTAL_TCP[2][:3])
        self.assertAlmostEqual(lifted[2][3] - HORIZONTAL_TCP[2][3], .015)

    def test_v_lead_in_has_separate_height_alignment(self):
        route = v_place_waypoints(HORIZONTAL_TCP, lead_in_m=.05, entry_raise_m=.015,
                                  max_axis_tilt_rad=math.radians(2))
        self.assertAlmostEqual(route["align"][0][3], .65)
        self.assertAlmostEqual(route["raised_approach"][2][3], 1.015)
        self.assertAlmostEqual(route["align"][2][3], route["seat"][2][3])
        self.assertEqual(route["seat"], HORIZONTAL_TCP)

    def test_dual_left_offset_is_in_taught_right_grasp_frame(self):
        relative = ((1, 0, 0, .2), (0, 1, 0, 0), (0, 0, 1, .1), (0, 0, 0, 1))
        pair = v_grasp_pair(HORIZONTAL_TCP, relative)
        self.assertAlmostEqual(pair["left"][0][3], .8)
        self.assertAlmostEqual(pair["left"][1][3], -.4)
        self.assertEqual(pair["right"], HORIZONTAL_TCP)

    def test_dual_start_requires_measured_overlap_and_bounded_skew(self):
        proof = validate_dual_motion_timing((10, 90), (12, 100), max_start_skew_ns=5)
        self.assertEqual(proof, dict(start_skew_ns=2, motion_overlap_ns=78))
        with self.assertRaisesRegex(RuntimeError, "NOT_SIMULTANEOUS"):
            validate_dual_motion_timing((10, 90), (90, 100), max_start_skew_ns=100)
        with self.assertRaisesRegex(RuntimeError, "NOT_SIMULTANEOUS"):
            validate_dual_motion_timing((10, 90), (16, 100), max_start_skew_ns=5)

    def test_stage_contracts_reject_skipping_or_missing_proofs(self):
        for code, stages in WORKFLOWS.items():
            events = []
            for stage, proofs in stages:
                self.assertEqual(next_stage(code, "run", events), stage)
                incomplete = dict(run_id="run", state="CONFIRMED", stage=stage, proofs={})
                with self.assertRaisesRegex(ValueError, "PROOF_MISSING"):
                    next_stage(code, "run", events+[incomplete])
                events.append(dict(incomplete, proofs=dict.fromkeys(proofs, True)))
            self.assertIsNone(next_stage(code, "run", events))
            with self.assertRaisesRegex(ValueError, "STAGE_NOT_CONFIRMED"):
                next_stage(code, "different-run", events)


if __name__=="__main__":
    unittest.main()
