"""Shared dryer fetch/place implementation; slot geometry comes from the live registry."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import time
import uuid
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import numpy as np
from scipy.spatial.transform import Rotation
from slot_parameters import clearance_mm, slot_key, function_code, runtime_settings
from pregrasp import EpicClient, detection_dict, transform_xyz_rpy

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def load(path):
    return json.loads((ROOT / path).read_text())


def rpc(method, *args):
    data = json.dumps(dict(method=method, args=args)).encode()
    req = Request("http://127.0.0.1:8766/v1/call", data=data,
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=180) as res:
            return json.load(res)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method}: HTTP {error.code}: {detail}") from error


def wait_stable():
    os.environ.update(native_environment())
    from ares_r.motion.mirror_native import snapshot
    previous = None
    stable = 0
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        state = snapshot(ROOT / "native/jaka_joint_mirror", "right")
        current = np.asarray(state["actual_rad"])
        stable = stable + 1 if previous is not None and np.max(np.abs(current-previous)) <= np.deg2rad(0.1) else 0
        if stable >= 3:
            return
        previous = current
        time.sleep(.15)
    raise RuntimeError("Right arm has not settled")


def move(target, mode, *, linear_speed_mm_s=None):
    if linear_speed_mm_s is None:
        linear_speed_mm_s = runtime_settings()["movel_speed_mm_s"]
    wait_stable()
    pose = [*target[:3, 3], *Rotation.from_matrix(target[:3, :3]).as_euler("xyz")]
    plan = rpc("manual_pose_prepare", dict(arm="right", frame="BODY", pose=pose,
               translation_unit="m", rotation_unit="rad", control_mode=mode, base_monitor_mode="BODY_LOCAL_SLAM_DIAGNOSTIC", native_velocity_rad_s=.12, native_acceleration_rad_s2=.10, linear_speed_mm_s=linear_speed_mm_s))
    execute_prepared(plan)


def execute_prepared(plan):
    cmd = uuid.uuid4().hex
    try:
        rpc("manual_pose_execute", dict(plan_id=plan["plan_id"], manifest_hash=plan["manifest_hash"],
            authorization="EXECUTE MANUAL POSE", onsite_observer_confirmed=True, command_id=cmd))
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            state = rpc("physical_status")
            if state.get("plan_id") != plan["plan_id"]:
                raise RuntimeError("Motion ownership changed")
            if state["state"] == "SUCCEEDED" and state.get("execution_result", {}).get("target_reached"):
                return
            if state["state"] != "RUNNING":
                log = ROOT / state.get("log", "missing.log")
                detail = log.read_text()[-6000:] if log.is_file() else str(state)
                raise RuntimeError("Motion execution failed; log=" + str(log) + "\n" + detail)
            time.sleep(.15)
        raise TimeoutError("Motion arrival timeout")
    except BaseException as original:
        try:
            if rpc("physical_status").get("plan_id") == plan["plan_id"]:
                rpc("operations_stop")
        except Exception as stop_error:
            # Preserve the first failure if status/stop itself is unavailable.
            print(f"Stop/status also failed: {stop_error}; original: {original}", flush=True)
        raise


def move_lower_center(out, stage):
    wait_stable()
    speed = runtime_settings()["movel_speed_mm_s"]
    print(f"{stage}: MoveL{speed} to right/lower_center", flush=True)
    plan = rpc("saved_pose_prepare", dict(pose_id="right/lower_center",
               control_mode="JAKA_MOVEL", linear_speed_mm_s=speed))
    (out / (stage + "-lower-center-plan.json")).write_text(json.dumps(plan, indent=2))
    execute_prepared(plan)
    return plan


def grip(raw, out=None):
    settings = runtime_settings()
    record = dict(target_raw=raw, delay_s=settings["gripper_readback_delay_s"],
                  at_unix=time.time(), state="START")
    def save():
        if out is not None:
            with (out / "gripper-commands.jsonl").open("a") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    try:
        result = rpc("manual_gripper", dict(arm="right", operation="set", position_raw=raw,
                     authorization="SET MANUAL GRIPPER", command_id=uuid.uuid4().hex))
        record["command_result"] = result
        if result.get("state") != "SUCCEEDED":
            raise RuntimeError("GRIPPER_COMMAND_FAILED: " + str(result))
        # Read only after the extra settling delay; never re-send closure/opening.
        time.sleep(settings["gripper_readback_delay_s"])
        actual = rpc("manual_gripper", dict(arm="right", operation="read"))
        record["delayed_readback"] = actual
        if actual.get("state") != "SUCCEEDED":
            raise RuntimeError("GRIPPER_READBACK_FAILED: " + str(actual))
        value = float(actual["actual_raw"])
        if not np.isfinite(value):
            raise RuntimeError("GRIPPER_READBACK_NONFINITE")
        if raw and abs(value-raw) > settings["gripper_open_tolerance_raw"]:
            raise RuntimeError(f"GRIPPER_ARRIVAL_FAILED after {settings['gripper_readback_delay_s']}s: target={raw}, actual={value}, tolerance={settings['gripper_open_tolerance_raw']}")
        record["state"] = "PASS"
        save()
        return value
    except BaseException as error:
        record.update(state="FAILED", error=str(error))
        save()
        raise


def native_environment():
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = "/home/yikun/JAKA/lib:" + env.get("LD_LIBRARY_PATH", "")
    env["LD_BIND_NOW"] = "1"
    return env


def check_native(env):
    result = subprocess.run(["ldd", "-r", str(HERE / "withdraw")],
                            env=env, text=True, capture_output=True, check=True)
    output = result.stdout + result.stderr
    if ("undefined symbol" in output or "not found" in output
            or "libjakaAPI.so => /home/yikun/JAKA/lib/libjakaAPI.so" not in output):
        raise RuntimeError("JAKA library check failed: " + output)
    print("JAKA native library check PASS", flush=True)


def scan_slot(number, out=None):
    settings = runtime_settings()
    config = load("config/system.json")
    slot = load("worklog/runtime/operations/state.json")["dryer"]["slots"][slot_key(number)]
    if slot["offset_frame"] != "DETECTION":
        raise ValueError("Expected DETECTION slot offset")
    mount = load("config/robot_world.json")["arms"]["right"]
    base = transform_xyz_rpy(mount["base_xyz_m"], mount["base_rpy_rad"])
    offset = slot["offset_m_rad"]
    offset_T = transform_xyz_rpy(offset[:3], offset[3:])
    client = EpicClient(config["epic"])
    # Keep the Epic guard/audit wrapper, but count one physical request per sample.
    client.detection_max_attempts = 1
    record = dict(slot_number=number, slot=slot, settings=settings, mount=mount, base_to_body=base.tolist(), detection_to_slot=offset_T.tolist(), profile=config["epic"].get("task_profiles", {}).get("right_place_rightmost"), groups=[], state="SCANNING")
    seen_ids = set()
    def save():
        if out is not None:
            (out / "detection-pairs.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
    save()
    try:
        for group in range(1, settings["detection_pair_max_groups"]+1):
            pair = dict(group=group, samples=[], state="SCANNING")
            record["groups"].append(pair)
            targets = []
            for index in (1, 2):
                tick = time.monotonic()
                detection = detection_dict(client._detect_profile(
                    "right_place_rightmost", "place:dryer_shared_slot"))
                sample = dict(index=index, detection=detection, elapsed_s=time.monotonic()-tick)
                pair["samples"].append(sample)
                try:
                    request_id = detection.get("request_id")
                    if not detection.get("success"):
                        raise ValueError(str(detection.get("error")))
                    if not request_id or request_id in seen_ids:
                        raise ValueError("DETECTION_REQUEST_ID_NOT_FRESH")
                    seen_ids.add(request_id)
                    v = np.asarray(detection["pose"]["values"], dtype=float)
                    if v.shape != (6,) or not np.isfinite(v).all():
                        raise ValueError("INVALID_DETECTION_POSE")
                    target = base @ transform_xyz_rpy(v[:3], v[3:]) @ offset_T
                    sample["target_body"] = target.tolist()
                    targets.append(target)
                except (ValueError, TypeError, KeyError) as error:
                    sample["error"] = str(error)
                    targets.append(None)
                save()
            first, second = targets
            if first is not None and second is not None:
                distance = float(np.linalg.norm(first[:3,3]-second[:3,3])*1000)
                angle = float(np.degrees(Rotation.from_matrix(first[:3,:3].T @ second[:3,:3]).magnitude()))
                pair.update(position_delta_mm=distance, rotation_delta_deg=angle)
                if (distance <= settings["detection_pair_position_tolerance_mm"] + 1e-9
                        and angle <= settings["detection_pair_rotation_tolerance_deg"] + 1e-9):
                    pair["state"] = "PASS"
                    record.update(state="PASS", accepted_group=group, selected_sample=2)
                    save()
                    print(f"ID3 pair {group} PASS: {distance:.3f}mm / {angle:.3f}deg; using second observation", flush=True)
                    return pair["samples"][1]["detection"], slot, base, second
            pair["state"] = "REJECTED"
            save()
            print(f"ID3 pair {group} rejected: position={pair.get('position_delta_mm')}mm rotation={pair.get('rotation_delta_deg')}deg", flush=True)
        raise RuntimeError("DETECTION_PAIRS_EXHAUSTED: no pair within 5mm / 2deg; see detection-pairs.json")
    except BaseException as error:
        record.update(state="FAILED", error=str(error))
        save()
        raise


def run_fetch(args):
    execute = args.execute
    slot_id = slot_key(args.slot)
    code = function_code("F", args.slot)
    height_mm = clearance_mm()
    env = native_environment()
    os.environ.update(env)
    check_native(env)
    if args.check_runtime:
        return
    out = ROOT / f"worklog/evidence/dryer-slot{args.slot}-fetch" / str(time.time_ns())
    out.mkdir(parents=True)
    stage = "START"
    try:
        stage = "SCAN_ID3"
        detection, slot, base, grasp = scan_slot(args.slot, out)
        pre = grasp.copy()
        pre[:3, 3] -= .055 * grasp[:3, 2]
        back = -grasp[:3, 2].copy()
        back[2] = 0
        if np.linalg.norm(back) < .9:
            raise ValueError("Expected nearly horizontal approach")
        back /= np.linalg.norm(back)
        print("BODY mm: pregrasp / grasp", pre[:3, 3]*1000, grasp[:3, 3]*1000, flush=True)
        if not execute:
            return
        limits = load("config/jaka_mini2_motion.site.json")
        cfg = load("config/tray_to_groove_v2.json")["grasp_verification"]
        (out / "inputs.json").write_text(json.dumps(dict(function=code, slot_number=args.slot, slot_id=slot_id, detection=detection, slot=slot, clearance_mm=height_mm, grasp_body=grasp.tolist(), pregrasp_body=pre.tolist()), indent=2))
        base_r = base[:3, :3].T
        values = [*(base_r @ (grasp[:3, 3] - base[:3, 3])*1000),
                  *(base_r @ [0, 0, 1]), *(base_r @ back), *limits["lower_rad"], *limits["upper_rad"], height_mm]
        path = out / "withdraw.txt"
        path.write_text(" ".join(map(str, values)))
        stage = "OPEN40"
        grip(400, out)
        stage = "PREGRASP"
        move(pre, "JAKA_MOVEL")
        stage = "ADVANCE_TO_GRASP"
        move(grasp, "JAKA_MOVEL")
        stage = "CLOSE_AND_VERIFY"
        first = grip(0, out)
        reads = [dict(position_raw=first, at_unix=time.time())]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            time.sleep(.25)
            sample = rpc("manual_gripper", dict(arm="right", operation="read"))
            if sample.get("state") != "SUCCEEDED":
                raise RuntimeError("Gripper readback failed: " + str(sample))
            reads.append(dict(position_raw=sample["actual_raw"], at_unix=time.time()))
            (out / "gripper-close-readbacks.json").write_text(json.dumps(reads, indent=2))
            window = [r["position_raw"] for r in reads[-4:]]
            if len(window) == 4 and max(window)-min(window) <= cfg["maximum_readback_spread_raw"]:
                if min(window) <= cfg["minimum_hold_above_closed_raw"] or max(window) >= 380:
                    raise RuntimeError(f"Stable gripper position does not confirm grasp: {window}")
                break
        else:
            raise RuntimeError(f"Gripper did not settle within 5s: {reads}")
        stage = "LIFT_WITHDRAW"
        subprocess.run([str(HERE / "withdraw"), str(path)], check=True, env=env)
        stage = "FINISH_LOWER_CENTER"
        plan = move_lower_center(out, "finish")
        (out / "result.json").write_text(json.dumps(dict(
            success=True, revision="DRYER_SHARED_V1.1_20261202", state="HOLD_LOWER_CENTER", function=code, slot_number=args.slot, slot_id=slot_id,
            plan_id=plan["plan_id"], completed_at_unix=time.time()), indent=2))
        print(f"{args.slot}号位取料结束，已到 right/lower_center，夹爪保持闭合。", flush=True)
    except BaseException as error:
        message = str(error) or type(error).__name__
        codes = re.findall(r"errcode=(-?\d+)", message)
        failure = dict(success=False, state="INTERRUPTED" if isinstance(error, KeyboardInterrupt) else "FAILED",
                       stage=stage, function=code, slot_number=args.slot,
                       error=message, completed_at_unix=time.time())
        if codes:
            failure["controller_error_code"] = int(codes[-1])
            failure["controller_error_hex"] = hex(int(codes[-1]))
        (out / "result.json").write_text(json.dumps(failure, indent=2, ensure_ascii=False))
        print(f"{code} failed at {stage}; evidence={out}; {message}", flush=True)
        raise


def run_place(args):
    slot_id = slot_key(args.slot)
    code = function_code("P", args.slot)
    out = ROOT / f"worklog/evidence/{code}" / str(time.time_ns())
    out.mkdir(parents=True)
    record = dict(function=code, slot_number=args.slot, slot_id=slot_id, status="CANDIDATE", revision="DRYER_SHARED_V1.1_20261202", approach_backend="JAKA_MOVEL", approach_speed_mm_s=runtime_settings()["movel_speed_mm_s"], events=[])
    def save():
        (out / "result.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
    try:
        if args.execute:
            event = dict(stage="START_LOWER_CENTER", state="START", at_unix=time.time())
            record["events"].append(event)
            save()
            move_lower_center(out, "start")
            event.update(state="PASS", completed_at_unix=time.time())
            save()
        d, slot, base, grasp = scan_slot(args.slot, out)
        record["detection"] = d
        above = grasp.copy()
        above[2,3] += clearance_mm()/1000
        retreat = grasp.copy()
        retreat[:3,3] -= .055 * grasp[:3,2]
        record.update(slot=slot, targets={k:t.tolist() for k,t in
                      dict(above=above,place=grasp,retreat=retreat).items()})
        save()
        print(json.dumps(record["targets"]), flush=True)
        if not args.execute:
            record["state"] = "DETECTED_NO_MOTION"
            save()
            return
        for name, action in [
            ("PLAN_TO_ABOVE", lambda:move(above,"JAKA_MOVEL")),
            ("DESCEND_TO_SLOT", lambda:move(grasp,"JAKA_MOVEL")),
            ("RELEASE40", lambda:grip(400, out)),
            ("RETREAT55", lambda:move(retreat,"JAKA_MOVEL")),
            ("FINISH_LOWER_CENTER", lambda:move_lower_center(out, "finish")),
        ]:
            event = dict(stage=name,state="START",at_unix=time.time())
            record["events"].append(event)
            save()
            action()
            event.update(state="PASS",completed_at_unix=time.time())
            save()
        record["state"] = "COMPLETED"
        record["terminal_pose"] = "right/lower_center"
        save()
        print(f"{code} completed",flush=True)
    except BaseException as error:
        record.update(state="FAILED",error=str(error))
        save()
        raise
