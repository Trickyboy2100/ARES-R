"""Offline preparation for the U/V/W concrete specimen workcell."""

import math
from ares_r.adapters.continuous_grip import grasp_step, grip_plan
import time

from ares_r.adapters.epic_detection_retry import retryable_result
from ares_r.id14 import MAX_ATTEMPTS, layout_valid, LIFT_MM, RETREAT_MM, RETURN_POSE


U_LIFT_M = LIFT_MM / 1000
U14_PREOPEN_RAW = 700
U14_CLOSE_RAW = 0
U14_FORCE_RAW = 1000
U14_APPROACH_M = .055


def u14_pick_to_close(gripper, move_pre, advance, *, check_cancelled, sleep=time.sleep):
    """ID14 candidate for a fresh, empty right hand. No lift or automatic retry.

    The two motion callbacks must return True only after arrival. Never replay
    this segment to resume a manually held specimen.
    """
    check_cancelled()
    gripper.move_to(U14_PREOPEN_RAW)
    for _ in range(15):
        sleep(.1)
        check_cancelled()
        opening = gripper.position()
        if type(opening) is int and abs(opening - U14_PREOPEN_RAW) <= 20:
            break
    else:
        raise RuntimeError("U14_PREOPEN_UNCONFIRMED")
    check_cancelled()
    if move_pre() is not True:
        raise RuntimeError("U14_PREGRASP_UNCONFIRMED")
    check_cancelled()
    if advance(U14_APPROACH_M) is not True:
        raise RuntimeError("U14_GRASP_POSE_UNCONFIRMED")
    check_cancelled()
    ack=grasp_step(gripper,'RU0F0','u_close')
    if ack.get('acknowledged') is not True:
        raise RuntimeError('U14_CONTINUOUS_CATCH_UNCONFIRMED')
    return dict(state="CLOSE_SENT",preopen_raw=opening,force_setting_raw=U14_FORCE_RAW,
                command="0x18",acknowledged=True,right_grasp_confirmed=False)


def vw_catch(gripper, code, key, *, check_cancelled, brush_threshold=None):
    if code not in ('RV0F0','RW0P0'):
        raise ValueError('VW_GRIP_STAGE_REQUIRED')
    check_cancelled()
    return grasp_step(gripper,code,key,brush_threshold=brush_threshold)


def match_u_group(capture, *, profile, expected_count, maximum_attempts=MAX_ATTEMPTS, timeout_s, min_center_spacing_m,
                  audit, check_cancelled, clock=time.monotonic, selected_only=False):
    """A fresh ID14 frame can contain one camera-selected grasp for N objects.
    Never infer a physical slot from the index of the returned pose.
    """
    profile.validate()
    if (profile.arm, profile.purpose, profile.space_id, profile.object_id) != ("right", "pick", 2, 14):
        raise ValueError("U_ID14_PROFILE_MISMATCH")
    if not (selected_only and expected_count is None) and (type(expected_count) is not int or expected_count not in (1, 2, 3)):
        raise ValueError("U_ID14_EXPECTED_COUNT_INVALID")
    if (type(maximum_attempts) is not int or maximum_attempts < 1
            or not math.isfinite(timeout_s) or timeout_s <= 0
            or not math.isfinite(min_center_spacing_m) or min_center_spacing_m <= 0):
        raise ValueError("U_ID14_CAPTURE_BUDGET_OR_SPACING_INVALID")
    maximum_attempts=min(MAX_ATTEMPTS,maximum_attempts)
    deadline = clock() + timeout_s
    seen = set()
    for attempt in range(1, maximum_attempts + 1):
        check_cancelled()
        remaining = deadline - clock()
        if remaining <= 0:
            break
        result = capture(remaining)
        check_cancelled()
        if clock() >= deadline:
            audit(dict(attempt=attempt, request_id=result.request_id, state="FAILED",
                       code="U_ID14_CAPTURE_DEADLINE", raw_response=result.raw_response))
            break
        meta = result.meta or {}
        candidates = result.candidates or ()
        count = meta.get("object_count")
        is_new = bool(result.request_id and result.request_id not in seen)
        seen.add(result.request_id)
        if not is_new:
            code = "U_ID14_STALE_CAPTURE"
        elif not result.success:
            code = "U_ID14_CAPTURE_RETRYABLE" if retryable_result(result) else "U_ID14_CAPTURE_FAILED"
        elif (meta.get("command_code"),meta.get("status"))!=(320,0) or (meta.get("space_id"), meta.get("object_id"), meta.get("request_command")) != (
                profile.space_id, profile.object_id, profile.command):
            code = "U_ID14_PROFILE_MISMATCH"
        elif type(count) is not int or count < 1:
            code = "U_ID14_COUNT_INVALID"
        elif expected_count is not None and count != expected_count:
            code = "U_ID14_COUNT_MISMATCH"
        elif selected_only and (type(meta.get("pose_count")) is not int or meta["pose_count"]!=1 or len(candidates)!=1):
            code = "U_ID14_SINGLE_POSE_REQUIRED"
        elif ((not selected_only and not layout_valid(count,meta.get("pose_count"),len(candidates)))
                or any(pose.frame_id != profile.output_frame or any(not math.isfinite(v) for v in pose.values())
                       for pose in candidates)):
            code = "U_ID14_POSE_MAPPING_UNVERIFIED"
        elif any(math.dist(first.values()[:3], second.values()[:3]) < min_center_spacing_m
                 for i, first in enumerate(candidates) for second in candidates[i+1:]):
            code = "U_ID14_POSES_NOT_DISTINCT"
        else:
            code = "U_ID14_COUNT_CONFIRMED"
        retry = code in ("U_ID14_SINGLE_POSE_REQUIRED", "U_ID14_CAPTURE_RETRYABLE", "U_ID14_COUNT_MISMATCH", "U_ID14_POSES_NOT_DISTINCT")
        audit(dict(attempt=attempt, request_id=result.request_id, expected_count=expected_count,
                   object_count=count, pose_count=meta.get("pose_count"), code=code,
                   raw_response=result.raw_response, error=result.error,
                   state="CONFIRMED" if code == "U_ID14_COUNT_CONFIRMED" else "RETRY" if retry and attempt<maximum_attempts else "FAILED"))
        if code == "U_ID14_COUNT_CONFIRMED":
            return result
        if not retry:
            raise RuntimeError(code)
    raise TimeoutError(f"U_ID14_EXPECTED_COUNT_NOT_REACHED expected={expected_count} attempts={len(seen)}"
                       f" last={meta.get('object_count') if seen else None} reason={code if seen else 'DEADLINE'}")


def _rigid_transform(value):
    """Require a proper homogeneous transform. Pose translations are in metres."""
    if len(value) != 4 or any(len(row) != 4 for row in value):
        raise ValueError("CONCRETE_POSE_SHAPE_INVALID")
    rows = tuple(tuple(float(item) for item in row) for row in value)
    if not all(math.isfinite(item) for row in rows for item in row):
        raise ValueError("CONCRETE_POSE_NOT_FINITE")
    if rows[3] != (0, 0, 0, 1):
        raise ValueError("CONCRETE_POSE_HOMOGENEOUS_ROW_INVALID")
    axes = [tuple(row[i] for row in rows[:3]) for i in range(3)]
    def dot(a, b):
        return sum(x*y for x, y in zip(a, b))

    x, y, z = axes
    cross_xy = (x[1]*y[2]-x[2]*y[1], x[2]*y[0]-x[0]*y[2], x[0]*y[1]-x[1]*y[0])
    if (any(abs(dot(axis, axis)-1) > 1e-6 for axis in axes)
            or any(abs(dot(a, b)) > 1e-6 for a, b in ((x, y), (x, z), (y, z)))
            or abs(dot(cross_xy, z)-1) > 1e-6):
        raise ValueError("CONCRETE_POSE_ROTATION_INVALID")
    return rows


def _translated(pose, body_offset):
    xyz = tuple(pose[i][3]+body_offset[i] for i in range(3))
    return tuple(pose[i][:3]+(xyz[i],) for i in range(3)) + (pose[3],)


def u_lift_target(actual_grasp_body):
    """Lift along BODY +Z at the actual wrist attitude after closure."""
    return _translated(_rigid_transform(actual_grasp_body), (0, 0, U_LIFT_M))


def u14_step4(actual_grasp_body, pre_body, grasp_body):
    """One lift and one reverse translation. All inputs are BODY transforms in metres."""
    pre, grasp = map(_rigid_transform, (pre_body, grasp_body))
    delta = [grasp[i][3] - pre[i][3] for i in range(3)]
    length = math.sqrt(sum(v*v for v in delta))
    if abs(length-U14_APPROACH_M) > .001 or any(
            abs(delta[i]/length - grasp[i][2]) > .005 for i in range(3)):
        raise ValueError("U14_APPROACH_REFERENCE_INVALID")
    up = u_lift_target(actual_grasp_body)
    return up, _translated(up, [-v/length*RETREAT_MM/1000 for v in delta])


def u14_step4_request(actual_grasp_body, pre_body, grasp_body):
    """Two stopped MoveL segments in the shared manual sequence protocol. No gripper I/O."""
    from scipy.spatial.transform import Rotation
    poses = [[m[i][3] for i in range(3)] +
             Rotation.from_matrix([row[:3] for row in m[:3]]).as_euler('xyz').tolist()
             for m in u14_step4(actual_grasp_body, pre_body, grasp_body)]
    return dict(arm='right', frame='BODY', translation_unit='m', rotation_unit='rad',
                control_mode='JAKA_MOVEL', linear_speed_mm_s=10, pose=poses[0],
                sequence_scope='DRYER_B_V1', sequence_body_poses=poses, sequence_grippers=[])


def u14_step5_target(site, *, withdrawal_confirmed, hold_confirmed):
    """Resolve separately from step 4, using the currently calibrated saved pose."""
    if withdrawal_confirmed is not True or hold_confirmed is not True:
        raise ValueError('U14_RETURN_REQUIRES_CONFIRMED_RETRACTION_AND_HOLD')
    from ares_r.motion.saved_pose_tcp import reset_target
    return reset_target(site, RETURN_POSE)


def v_place_waypoints(seat_body, *, lead_in_m, entry_raise_m, max_axis_tilt_rad):
    """Approach from behind/above, align, then insert along the detected TCP +Z."""
    if (not all(math.isfinite(value) for value in (lead_in_m, entry_raise_m, max_axis_tilt_rad))
            or lead_in_m <= 0 or not .01 <= entry_raise_m <= .02
            or not 0 <= max_axis_tilt_rad < math.pi/2):
        raise ValueError("V_ID16_LEAD_IN_INVALID")
    seat = _rigid_transform(seat_body)
    forward = tuple(row[2] for row in seat[:3])
    if abs(forward[2]) > math.sin(max_axis_tilt_rad) + 1e-12:
        raise ValueError("V_ID16_INSERTION_AXIS_NOT_HORIZONTAL")
    behind = _translated(seat, tuple(-lead_in_m*component for component in forward))
    return dict(raised_approach=_translated(behind, (0, 0, entry_raise_m)), align=behind, seat=seat)


def v_grasp_pair(right_body, right_to_left_tcp):
    """Use the taught transform T_right_TCP_left_TCP for the left grasp."""
    right = _rigid_transform(right_body)
    offset = _rigid_transform(right_to_left_tcp)
    left = tuple(tuple(sum(right[i][k]*offset[k][j] for k in range(4))
                       for j in range(4)) for i in range(4))
    return dict(right=right, left=_rigid_transform(left))


def validate_dual_motion_timing(left_window_ns, right_window_ns, *, max_start_skew_ns):
    """Check effective motion intervals recorded on the same monotonic clock."""
    values = (*left_window_ns, *right_window_ns, max_start_skew_ns)
    if (len(left_window_ns) != 2 or len(right_window_ns) != 2
            or any(type(value) is not int or value < 0 for value in values)):
        raise ValueError("CONCRETE_DUAL_MOTION_CLOCK_INVALID")
    left_start, left_end = left_window_ns
    right_start, right_end = right_window_ns
    if left_end <= left_start or right_end <= right_start:
        raise ValueError("CONCRETE_DUAL_MOTION_WINDOW_INVALID")
    skew = abs(left_start-right_start)
    overlap = min(left_end, right_end)-max(left_start, right_start)
    if skew > max_start_skew_ns or overlap <= 0:
        raise RuntimeError("CONCRETE_DUAL_MOTION_NOT_SIMULTANEOUS")
    return dict(start_skew_ns=skew, motion_overlap_ns=overlap)


# Each pair is a stage and the observations it needs before reporting success.
# These contracts check offline transcripts. They cannot authorize real motion.
WORKFLOWS = {
    "RU0F0-02": (
        ("U_SCAN_ID14", ("expected_count_confirmed", "grasp_pose_set_validated")),
        ("U_PICK_MIDPOINT", ("selected_slot_bound", "right_grasp_confirmed")),
        ("U_LIFT_RETRACT", ("right_lift_5mm_confirmed","reverse_80mm_confirmed")),
        ("U_RETURN_LOWER_CENTER", ("right_lower_center_reached", "specimen_roll_preserved", "right_grasp_confirmed")),
    ),
    "RV0P0": (
        ("V_SCAN_ID16", ("fixture_target_bound",)),
        ("V_ALIGN_INSERT", ("right_seat_reached", "specimen_supported")),
        ("V_RELEASE_AND_RETREAT", ("right_release_confirmed", "right_clear_of_fixture")),
        ("V_ROTATE_OPEN_PUSHER", ("recorded_rotation_direction_used", "right_rotated_90deg", "right_open_100pct")),
        ("V_PUSH", ("specimen_push_complete",)),
        ("V_RETREAT_AND_CENTER_BOTH", ("right_clear_of_fixture", "right_center_reached", "left_center_reached")),
    ),
    "RV0F0": (
        ("V_SCAN_ID18", ("right_grasp_target_bound", "left_relative_target_bound")),
        ("V_DUAL_PREPARE", ("pair_path_validated", "both_controllers_ready")),
        ("V_DUAL_GRASP", ("shared_launch_confirmed", "both_start_times_within_bound",
                          "both_arrived_before_closure", "left_grasp_confirmed", "right_grasp_confirmed")),
        ("V_DUAL_RETRACT_HOLD", ("shared_launch_confirmed", "both_start_times_within_bound",
                                 "left_carry_pose_reached", "right_carry_pose_reached",
                                 "left_grasp_confirmed", "right_grasp_confirmed")),
    ),
    "RW0P0": (
        ("W_SCAN_ID17", ("fixture_target_bound", "press_ready")),
        ("W_RIGHT_SEAT_1", ("first_specimen_supported", "right_release_confirmed")),
        ("W_BRUSH_PUSH_1", ("brush_grasp_confirmed", "first_specimen_inserted")),
        ("W_BRUSH_RETURN_1", ("brush_parked", "right_release_confirmed")),
        ("W_HANDOVER_RECEIVE", ("handover_path_validated", "right_grasp_confirmed", "left_grasp_confirmed")),
        ("W_HANDOVER_RELEASE_AND_SEPARATE", ("right_grasp_confirmed", "left_release_confirmed", "arms_separated")),
        ("W_CHECK_SECOND_POSITION", ("press_ready_for_second", "second_fixture_target_bound")),
        ("W_RIGHT_SEAT_2_LEFT_STOW", ("second_specimen_supported", "right_release_confirmed",
                                     "left_stow_pose_reached")),
        ("W_BRUSH_PUSH_2", ("brush_grasp_confirmed", "second_specimen_inserted")),
        ("W_BRUSH_RETURN_2", ("brush_parked", "right_release_confirmed")),
        ("W_STOW_BOTH", ("press_area_clear", "right_stow_pose_reached", "left_stow_pose_reached")),
    ),
}


def next_stage(block_id, run_id, confirmed):
    """Validate an ordered prefix of confirmations belonging to this run."""
    stages = WORKFLOWS[block_id]
    if not run_id or len(confirmed) > len(stages):
        raise ValueError("CONCRETE_WORKFLOW_TRANSCRIPT_INVALID")
    for entry, (stage, required) in zip(confirmed, stages):
        if (entry.get("run_id") != run_id or entry.get("stage") != stage
                or entry.get("state") != "CONFIRMED"):
            raise ValueError("CONCRETE_WORKFLOW_STAGE_NOT_CONFIRMED: " + stage)
        proofs = entry.get("proofs", {})
        for name in required:
            if proofs.get(name) is not True:
                raise ValueError("CONCRETE_WORKFLOW_PROOF_MISSING: " + name)
    return stages[len(confirmed)][0] if len(confirmed) < len(stages) else None
