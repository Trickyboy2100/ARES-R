"""Pure SE(3) teaching calculations. Does not solve IK, plan or send motion.

T_A_B maps coordinates expressed in B into A. RPY uses Rz(yaw)Ry(pitch)Rx(roll).
Offsets are applied once to the final TCP target, not to the detected reference.
"""
import math


def _keys(value, required, optional=(), where="input"):
    if not isinstance(value, dict):
        raise ValueError("OBJECT_REQUIRED:" + where)
    missing = set(required) - set(value)
    unknown = set(value) - set(required) - set(optional)
    if missing or unknown:
        raise ValueError("FIELDS:" + where + ":missing=" + str(sorted(missing)) + ":unknown=" + str(sorted(unknown)))


def _vector(values, where):
    def finite_number(v):
        try:
            return type(v) in (int, float) and math.isfinite(v)
        except OverflowError:
            return False
    if (not isinstance(values, list) or len(values) != 3
            or any(not finite_number(v) for v in values)):
        raise ValueError("FINITE_VECTOR3_REQUIRED:" + where)
    return [float(v) for v in values]


def _transform(value, where):
    _keys(value, ("translation_m", "rpy_rad"), where=where)
    p = _vector(value["translation_m"], where + ".translation_m")
    r, pitch, y = _vector(value["rpy_rad"], where + ".rpy_rad")
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(pitch), math.sin(pitch), math.cos(y), math.sin(y)
    return [[cy*cp, cy*sp*sr-sy*cr, cy*sp*cr+sy*sr, p[0]],
            [sy*cp, sy*sp*sr+cy*cr, sy*sp*cr-cy*sr, p[1]],
            [-sp, cp*sr, cp*cr, p[2]], [0., 0., 0., 1.]]


def _mul(a, b):
    result = [[sum(a[i][k]*b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    if not all(math.isfinite(v) for row in result for v in row):
        raise ValueError("NONFINITE_TRANSFORM_RESULT")
    return result


def _inverse(t):
    result = [[t[j][i] for j in range(3)] + [-sum(t[j][i]*t[j][3] for j in range(3))] for i in range(3)]
    return result + [[0., 0., 0., 1.]]


def _pose(t):
    # Matrices and axis vectors avoid ambiguous Euler decompositions near gimbal lock.
    return {"frame": "BODY", "translation_m": [t[i][3] for i in range(3)], "matrix4x4": t,
            "frame_axes_in_body": {axis: [t[i][j] for i in range(3)] for j, axis in enumerate(("X", "Y", "Z"))}}


def preview(data):
    _keys(data, ("schema_version", "evidence_kind", "pose_kind", "observation"),
          ("grasp", "slot", "seating", "held", "offset"))
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("SCHEMA_VERSION_UNSUPPORTED")
    if data["evidence_kind"] not in ("SYNTHETIC_EXAMPLE", "FROZEN_INPUT_UNVALIDATED"):
        raise ValueError("EVIDENCE_KIND_REQUIRED_NO_COMMISSIONING_INFERENCE")
    observation = data["observation"]
    _keys(observation, ("frame", "units", "translation_m", "rpy_rad"), where="observation")
    if observation["frame"] != "BODY" or observation["units"] != "m_rad":
        raise ValueError("BODY_M_RAD_REQUIRED_NO_IMPLICIT_CONVERSION")
    raw = _transform({k: observation[k] for k in ("translation_m", "rpy_rad")}, "observation")
    kind = data["pose_kind"]
    supplied = set(data) & {"grasp", "slot", "seating", "held"}
    if kind == "TCP_TARGET":
        if supplied:
            raise ValueError("TCP_TARGET_DOUBLE_COMPENSATION:already a TCP goal; no object/fixture transform allowed")
        goal, chain = raw, ["T_BODY_TCP_detected"]
    elif kind == "OBJECT_REFERENCE":
        if supplied != {"grasp"}:
            raise ValueError("OBJECT_REFERENCE_REQUIRES_ONLY_T_OBJECT_TCP_GRASP")
        goal = _mul(raw, _transform(data["grasp"], "T_OBJECT_TCP_grasp"))
        chain = ["T_BODY_OBJECT_detected", "T_OBJECT_TCP_grasp"]
    elif kind == "FIXTURE_REFERENCE":
        if supplied != {"slot", "seating", "held"}:
            raise ValueError("FIXTURE_REFERENCE_REQUIRES_SLOT_SEATING_HELD_RELATIONS")
        goal = _mul(_mul(_mul(raw, _transform(data["slot"], "T_FIXTURE_SLOT")),
                              _transform(data["seating"], "T_SLOT_OBJECT_desired")),
                    _inverse(_transform(data["held"], "T_TCP_OBJECT_held")))
        chain = ["T_BODY_FIXTURE_detected", "T_FIXTURE_SLOT", "T_SLOT_OBJECT_desired", "inverse(T_TCP_OBJECT_held)"]
    else:
        raise ValueError("POSE_KIND_UNSUPPORTED")
    if "offset" in data:
        offset = data["offset"]
        _keys(offset, ("frame", "translation_m", "rpy_rad"), where="offset")
        delta = _transform({k: offset[k] for k in ("translation_m", "rpy_rad")}, "offset")
        if offset["frame"] == "TCP":
            goal = _mul(goal, delta)
            chain.append("T_TCP_offset (local, applied once)")
        elif offset["frame"] == "BODY":
            # Rotate orientation around the TCP centre, not around the BODY origin.
            p = [goal[i][3] + delta[i][3] for i in range(3)]
            if not all(math.isfinite(v) for v in p):
                raise ValueError("NONFINITE_TRANSFORM_RESULT")
            goal = _mul(delta, goal)
            for i in range(3):
                goal[i][3] = p[i]
            chain.append("BODY increment at TCP centre (translation +, rotation pre-multiply)")
        else:
            raise ValueError("OFFSET_FRAME_MUST_BE_BODY_OR_TCP")
    return {"schema_version": 1, "status": "OFFLINE_MATH_ONLY", "physical_execution": False,
            "execution_package_ready": False, "ik_checked": False, "collision_checked": False,
            "evidence_kind": data["evidence_kind"], "pose_kind": kind,
            "convention": "T_A_B maps B into A; R=Rz(yaw)Ry(pitch)Rx(roll); SI metres/radians",
            "raw_body_pose": _pose(raw), "goal_body_pose": _pose(goal),
            "transform_chain": chain,
            "translation_change_body_m": [goal[i][3]-raw[i][3] for i in range(3)],
            "limitations": ["Input semantic labels and geometric relations are asserted by the author, not established by this calculation.",
                            "No nominal Epic axis mapping, tool calibration, target visibility, reachability or physical clearance is inferred.",
                            "Synthetic examples must not be sent to robot controls."]}
