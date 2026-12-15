"""Saved BODY targets for the canonical manual JAKA motion path."""
import argparse
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path

from scipy.spatial.transform import Rotation
import numpy as np

NAMES = {"center": "center", "front_high": "前高位"}
ARM_LABELS = {"left": "左臂", "right": "右臂"}
SPEEDS = {
    "joint_speed_rad_s": {"default": 0.2, "min": 0.001, "max": 0.4},
    "linear_speed_mm_s": {"default": 20, "min": 1, "max": 250},
}
LEGACY_MAX_SPEEDS = {"joint_speed_rad_s": 0.2, "linear_speed_mm_s": 100}
WIDE_NATIVE_BINARY = "jaka_manual_saved_pose_wide"


def speed_limits(root):
    wide_installed = (Path(root) / "native" / WIDE_NATIVE_BINARY).is_file()
    return {key: dict(settings, max=settings["max"] if wide_installed else LEGACY_MAX_SPEEDS[key])
            for key, settings in SPEEDS.items()}


def _store(root):
    return Path(root) / "config/manual_saved_poses.json"


def _read(path):
    return json.loads(path.read_text()) if path.is_file() else {"poses": {}}


def _pose_names(custom, arm):
    names = dict(NAMES)
    for key, record in custom.get("poses", {}).items():
        if not key.startswith(arm + "/"):
            continue
        name = key.split("/", 1)[1]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("INVALID_SAVED_POSE_NAME: " + key)
        names[name] = record.get("label", names.get(name, name))
    return names


def catalog(root):
    root = Path(root)
    custom_path = _store(root)
    registry_path = root / "config/arm_pose_registry.json"
    named_path = root / "config/named_poses.json"
    custom, registry, named = map(_read, (custom_path, registry_path, named_path))
    rows = []
    for arm in ("right", "left"):
        for name, label in _pose_names(custom, arm).items():
            key = arm + "/" + name
            record = custom["poses"].get(key)
            source = custom_path
            if not record and name in NAMES:
                registry_key = arm + ("/center" if name == "center" else "/front_" + arm + "_high_axes_aligned")
                record = registry["poses"].get(registry_key)
                source = registry_path
            if not record and name == "center":
                record = named["poses"].get("center", {}).get("arms", {}).get(arm)
                source = named_path
            record = record or {}
            target = record.get("target_body_m_rad") or record.get("body_tcp_target_m_rad")
            if target is None and record.get("T_body_tcp"):
                matrix = np.asarray(record["T_body_tcp"], dtype=float)
                if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
                        or not np.allclose(matrix[3], [0, 0, 0, 1], atol=1e-8)
                        or not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), atol=1e-6)
                        or not np.isclose(np.linalg.det(matrix[:3, :3]), 1, atol=1e-6)):
                    raise ValueError("INVALID_SAVED_POSE: " + key)
                target = [matrix[i][3] for i in range(3)] + Rotation.from_matrix(
                    [row[:3] for row in matrix[:3]]).as_euler("xyz").tolist()
            available = target is not None
            if available and (len(target) != 6 or not all(math.isfinite(float(v)) for v in target)):
                raise ValueError("INVALID_SAVED_POSE: " + key)
            rows.append(dict(pose_id=key, arm=arm, name=name,
                label=ARM_LABELS[arm] + " " + label, available=available,
                target_body_m_rad=target,
                revision=record.get("revision", str(record.get("captured_at_unix", ""))),
                source=str(source.relative_to(root)),
                source_sha256=hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else None,
                tool_id=record.get("tool_id"),
                provenance=record.get("provenance"),
                note=record.get("note", "") if available else "待保存该臂真实姿态"))
    return {"poses": rows, "default_control_mode": "JAKA_MOVEJ", **speed_limits(root)}


def prepare(backend, body):
    available = catalog(backend.root)
    row = next((v for v in available["poses"] if v["pose_id"] == body.get("pose_id")), None)
    if row is None or not row["available"]:
        raise ValueError("SAVED_POSE_NOT_AVAILABLE")
    mode = body.get("control_mode", "JAKA_MOVEJ")
    if mode not in ("JAKA_MOVEJ", "JAKA_MOVEL"):
        raise ValueError("SAVED_POSE_REQUIRES_JAKA_MODE")
    speed_key = "joint_speed_rad_s" if mode == "JAKA_MOVEJ" else "linear_speed_mm_s"
    limits = available[speed_key]
    speed = float(body.get(speed_key, limits["default"]))
    wide = speed > LEGACY_MAX_SPEEDS[speed_key]
    if (not math.isfinite(speed) or not limits["min"] <= speed <= limits["max"]
            or (wide and body.get("demo_console_token"))):
        raise ValueError("SPEED_OUT_OF_RANGE")
    request = dict(arm=row["arm"], pose=row["target_body_m_rad"], frame="BODY",
        translation_unit="m", rotation_unit="rad", control_mode=mode,
        saved_pose_binding=row, **{speed_key: speed})
    if wide:
        request["saved_pose_speed_profile"] = "WIDE_V1"
    result = backend.manual_pose_prepare(request)
    return dict(result, saved_pose=row, requested_speed=speed, speed_unit="rad/s" if mode == "JAKA_MOVEJ" else "mm/s")


def capture(backend, body):
    arm, name = body.get("arm"), body.get("name")
    if arm not in ARM_LABELS or name not in _pose_names(_read(_store(backend.root)), arm):
        raise ValueError("INVALID_ARM_OR_POSE_NAME")
    if body.get("confirm_save") is not True:
        raise ValueError("CONFIRM_SAVE_REQUIRED")
    from .mirror_native import snapshot
    from ..perception.robot_collision import transform_xyz_rpy
    import numpy as np
    backend.roundtrip.check_physical_access(body)
    backend.physical_status()
    with backend._physical_guard:
        if backend._console().active() or backend._base_running or backend._physical_process is not None:
            raise RuntimeError("PHYSICAL_OWNER_ACTIVE")
        root = Path(backend.root)
        before = snapshot(root / "native/jaka_joint_mirror", arm)
        after = snapshot(root / "native/jaka_joint_mirror", arm)
        if max(abs(a-b) for a,b in zip(before["actual_rad"],after["actual_rad"])) > .001:
            raise ValueError("ARM_MOVING_SAVE_AFTER_ARRIVAL")
        if before["tool_id"] != after["tool_id"] or before["tool_mm_rad"] != after["tool_mm_rad"]:
            raise ValueError("TOOL_CHANGED_DURING_CAPTURE")
        mount = _read(root / "config/robot_world.json")["arms"][arm]
        matrix = transform_xyz_rpy(mount["base_xyz_m"], mount["base_rpy_rad"]) @ transform_xyz_rpy(
            np.asarray(after["tcp_mm_rad"][:3])*.001, after["tcp_mm_rad"][3:])
        stamp = time.time_ns()
        record = dict(arm=arm, pose_id=arm+"/"+name, revision=str(stamp),
            captured_at_unix=time.time(), T_body_tcp=matrix.tolist(),
            joints_rad=after["actual_rad"], tool_id=after["tool_id"],
            tool_mm_rad=after["tool_mm_rad"], source="STATIONARY_CONTROLLER_READBACK")
        path = _store(root)
        data = _read(path)
        previous = data["poses"].get(record["pose_id"], {})
        for key in ("label", "station", "phase", "note"):
            if key in previous:
                record[key] = previous[key]
        if previous:
            record["previous_revision"] = previous.get("revision")
        evidence = root / "worklog/evidence/manual-saved-poses" / str(stamp)
        evidence.mkdir(parents=True)
        (evidence/"previous.json").write_text(json.dumps(data,indent=2))
        (evidence/"capture.json").write_text(json.dumps(dict(before=before,after=after,saved=record),indent=2))
        data["schema_version"] = 1
        data["poses"][record["pose_id"]] = record
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data,indent=2))
        os.replace(temporary,path)
    return dict(saved=record, evidence=str(evidence), motion_sent=False)


def dispatch(backend, words):
    parser = argparse.ArgumentParser(prog="manual-pose")
    subs = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "status", "stop"):
        subs.add_parser(action)
    for action in ("prepare", "save"):
        p = subs.add_parser(action)
        p.add_argument("arm",choices=tuple(ARM_LABELS))
        p.add_argument("name", help="该臂保存位置名称，使用 manual-pose list 查询")
        if action == "prepare":
            p.add_argument("--mode",choices=("MoveJ","MoveL"),default="MoveJ")
            p.add_argument("--speed",type=float)
        else:
            p.add_argument("--confirm",action="store_true")
    p = subs.add_parser("execute")
    p.add_argument("plan_id")
    p.add_argument("manifest_hash")
    p.add_argument("--confirmed",action="store_true")
    p.add_argument("--request-id",required=True)
    try:
        args = parser.parse_args(words)
    except SystemExit:
        raise ValueError("manual-pose list | prepare ARM NAME --mode MoveJ|MoveL --speed N | execute PLAN HASH --confirmed --request-id ID | save ARM NAME --confirm | status | stop")
    if args.action == "list":
        return catalog(backend.root)
    if args.action == "status":
        return backend.physical_status()
    if args.action == "stop":
        return backend.operations_stop()
    if args.action == "save":
        return capture(backend,dict(arm=args.arm,name=args.name,confirm_save=args.confirm))
    if args.action == "prepare":
        request=dict(pose_id=args.arm+"/"+args.name,control_mode="JAKA_"+args.mode.upper())
        if args.speed is not None:
            request["joint_speed_rad_s" if args.mode=="MoveJ" else "linear_speed_mm_s"]=args.speed
        return prepare(backend,request)
    return backend.manual_pose_execute(dict(plan_id=args.plan_id,manifest_hash=args.manifest_hash,
        authorization="EXECUTE MANUAL POSE",onsite_observer_confirmed=args.confirmed,command_id=args.request_id))
