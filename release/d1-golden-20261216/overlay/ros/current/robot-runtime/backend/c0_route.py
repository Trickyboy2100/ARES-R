"""Pure BODY path generation and advisory-model rejection before dispatch."""

import math

import c0_kinematics as k
import numpy as np
from scale_lower_center import fetch_route, place_route

from ares_r.motion.tcp_orientation import level_rotation, nearest_level_roll_branch

LIFT_MM = 100


def route(pick, target, center, lower):
    above, place, retreat = place_route(target, "C0")
    via = above.copy()
    via[:2, 3] = [0.615, -0.235]
    via[:3, :3] = level_rotation(
        math.radians(50), nearest_level_roll_branch(target[:3, :3])
    )
    if pick:
        pre, grasp, _ = fetch_route(target)
        raised = grasp.copy()
        raised[2, 3] += LIFT_MM / 1000
        return {"pre": pre, "grasp": grasp, "lift": raised, "via": via, "lower": lower}
    return {
        "center": center,
        "via": via,
        "preplace": above,
        "descend": place,
        "retreat": retreat,
        "lower": lower,
    }


def assess(start, actual_rad, waypoints, limits):
    # Model seeds can be off by a full turn. Anchor the continuous branch
    # to the measured joints, never choose another turn to make a plan pass.
    seed = np.asarray(actual_rad, float)
    if seed.shape != (6,) or not np.isfinite(seed).all():
        raise ValueError("SCALE_C0_JOINT_READ_INVALID")
    pieces = [start[None]]
    spans = {}
    i = 1
    for name, dst in waypoints.items():
        samples = k.interpolate(pieces[-1][-1], dst, True, False)
        pieces.append(samples)
        spans[name] = slice(i - 1, i + len(samples))
        i += len(samples)
    q, bound = k.solutions(np.concatenate(pieces)[None])
    q = q[:, 0]
    q += np.rint((seed - q[:, :1]) / (2 * np.pi)) * (2 * np.pi)
    errors = np.max(np.abs(q[:, 0] - seed), axis=1)
    index = int(errors.argmin())
    joints = q[index]
    error = np.degrees(errors[index])
    if not np.isfinite(joints).all() or not np.isfinite(bound).all() or error > 3:
        raise ValueError(f"SCALE_C0_BRANCH_UNVERIFIED: start error {error:.2f}deg")
    gap = np.degrees(
        np.minimum(
            joints - np.maximum(k.lo, limits["lower_rad"]),
            np.minimum(k.hi, limits["upper_rad"]) - joints,
        )
    )
    threshold = max(5.0, math.degrees(limits["soft_limit_margin_rad"]))
    middle = k.middle(joints)
    report = {
        "branch": k.branches[index],
        "start_error_deg": float(error),
        "segments": {},
        "blocked": [],
    }
    for name, s in spans.items():
        d = gap[s]
        step = float(np.max(np.degrees(np.abs(np.diff(joints[s], axis=0)))))
        row = {
            "min_joint_margin_deg": float(d.min()),
            "axis": int(d.argmin() % 6 + 1),
            "reach_margin_mm": float(bound[0, s].min()),
            "midline_margin_mm": float(middle[s].min()),
            "max_joint_step_deg": step,
            "samples": len(d) - 1,
        }
        report["segments"][name] = row
        if (
            d.min() < threshold
            or row["reach_margin_mm"] <= k.REVIEW_MM
            or row["midline_margin_mm"] <= k.REVIEW_MM
            or step > 10
        ):
            report["blocked"].append(name)
    if np.max(np.abs(joints[0] - joints[-1])) > np.pi:
        report["blocked"].append("wrap")
    return report
