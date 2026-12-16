"""Shared dryer fetch/place implementation; slot geometry comes from the live registry."""
import argparse
import functools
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
from slot_motion import slot_path, geometry_record
from pregrasp import EpicClient, detection_dict, transform_xyz_rpy

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


_TIMING_DIR = None
_LAST_PLAN_ID = None

def timed_stage(name):
    def decorate(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            begin = time.monotonic()
            row = dict(stage=name, started_at_unix=time.time(), state="START")
            print(json.dumps(dict(progress="START", stage=name)), flush=True)
            try:
                value = fn(*args, **kwargs)
                row["state"] = "PASS"
                return value
            except BaseException as error:
                row.update(state="FAILED", error=str(error) or type(error).__name__)
                raise
            finally:
                row["elapsed_s"] = time.monotonic()-begin
                if _TIMING_DIR is not None:
                    try:
                        with (_TIMING_DIR / "stage-timings.jsonl").open("a") as stream:
                            stream.write(json.dumps(row, ensure_ascii=False)+"\n")
                    except OSError as log_error:
                        print(f"Timing log unavailable: {log_error}", flush=True)
                print(json.dumps(dict(progress="END", stage=name, state=row["state"], phase_elapsed_s=row["elapsed_s"])), flush=True)
                print(f"TIMING {name} {row['state']} {row['elapsed_s']:.3f}s", flush=True)
        return run
    return decorate


def load(path):
    return json.loads((ROOT / path).read_text())


def rpc(method, *args):
    # Console owns this child; terminal calls retain their original semantics.
    token = os.environ.get("ARES_R_DEMO_CONSOLE_TOKEN")
    if token and args and isinstance(args[0], dict):
        args = (dict(args[0], demo_console_token=token), *args[1:])
    data = json.dumps(dict(method=method, args=args)).encode()
    req = Request("http://127.0.0.1:8766/v1/call", data=data,
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=180) as res:
            return json.load(res)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method}: HTTP {error.code}: {detail}") from error


@timed_stage("WAIT_STABLE")
def wait_stable():
    # One login, four fresh reads, instead of four independent SDK processes.
    os.environ.update(native_environment())
    from ares_r.motion.jaka_session import JakaMotionSession
    output = ROOT / "worklog/evidence/dryer-readonly-settle" / uuid.uuid4().hex
    deadline = time.monotonic()+10
    previous = None
    stable = 0
    with JakaMotionSession(ROOT, "right", owner_token="DRYER_READONLY_SETTLE",
            stop_file=output.parent/(output.name+".stop"), output=output,
            allow_execute=False) as session:
        while time.monotonic() < deadline:
            state = session.snapshot("right")
            current = np.asarray(state["actual_rad"], dtype=float)
            if current.shape != (6,) or not np.isfinite(current).all():
                raise RuntimeError("INVALID_JOINT_READBACK")
            stable = stable+1 if (previous is not None and state.get("in_position") is True
                and np.max(np.abs(current-previous)) <= np.deg2rad(0.1)) else 0
            if stable >= 3:
                return state
            previous = current
            time.sleep(.15)
    raise RuntimeError("Right arm has not settled")


@timed_stage("MOVE")
def move(target, mode, *, linear_speed_mm_s=None):
    if linear_speed_mm_s is None:
        linear_speed_mm_s = runtime_settings()["movel_speed_mm_s"]
    wait_stable()
    pose = [*target[:3, 3], *Rotation.from_matrix(target[:3, :3]).as_euler("xyz")]
    plan = rpc("manual_pose_prepare", dict(arm="right", frame="BODY", pose=pose,
               translation_unit="m", rotation_unit="rad", control_mode=mode, base_monitor_mode="BODY_LOCAL_SLAM_DIAGNOSTIC", native_velocity_rad_s=.12, native_acceleration_rad_s2=.10, linear_speed_mm_s=linear_speed_mm_s))
    execute_prepared(plan)


@timed_stage("MOVEL_SEQUENCE")
def move_sequence(targets, out, stage, *, grippers=None):
    wait_stable()
    poses = [[*t[:3,3], *Rotation.from_matrix(t[:3,:3]).as_euler("xyz")] for t in targets]
    plan = rpc("manual_pose_prepare", dict(arm="right", frame="BODY", pose=poses[0],
        translation_unit="m", rotation_unit="rad", control_mode="JAKA_MOVEL",
        base_monitor_mode="BODY_LOCAL_SLAM_DIAGNOSTIC", linear_speed_mm_s=runtime_settings()["movel_speed_mm_s"],
        sequence_scope="DRYER_B_V1", sequence_body_poses=poses, sequence_grippers=grippers or []))
    (out / (stage+"-sequence-plan.json")).write_text(json.dumps(plan,indent=2))
    execute_prepared(plan)
    return plan


def lower_center_target():
    return np.asarray(load("config/manual_saved_poses.json")["poses"]["right/lower_center"]["T_body_tcp"],dtype=float)


@timed_stage("EXECUTE_PREPARED")
def execute_prepared(plan):
    global _LAST_PLAN_ID
    _LAST_PLAN_ID = None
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
                _LAST_PLAN_ID = plan["plan_id"]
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


@timed_stage("LOWER_CENTER")
def move_lower_center(out, stage):
    state = wait_stable()
    # Only omit a zero-length start move after fresh, healthy, stationary readback.
    if stage == "start" and state is not None:
        pose = load("config/manual_saved_poses.json")["poses"]["right/lower_center"]
        mount = load("config/robot_world.json")["arms"]["right"]
        tcp = state["tcp_mm_rad"]
        actual = transform_xyz_rpy(mount["base_xyz_m"], mount["base_rpy_rad"]) @ transform_xyz_rpy(np.asarray(tcp[:3])*.001, tcp[3:])
        target = np.asarray(pose["T_body_tcp"])
        delta_mm = float(np.linalg.norm(actual[:3,3]-target[:3,3])*1000)
        delta_deg = float(np.degrees(Rotation.from_matrix(actual[:3,:3].T@target[:3,:3]).magnitude()))
        tool_matches = (state["tool_id"] == pose["tool_id"] and np.allclose(state["tool_mm_rad"], pose["tool_mm_rad"], atol=1e-7, rtol=0))
        if tool_matches and state.get("controller_health_passed") is True and state.get("in_position") is True and delta_mm<=1 and delta_deg<=.05:
            result = dict(plan_id=None, skipped=True, reason="ALREADY_AT_LOWER_CENTER",
                          pose_id="right/lower_center", position_error_mm=delta_mm,
                          orientation_error_deg=delta_deg, actual=state, saved_pose=pose)
            (out / "start-lower-center-plan.json").write_text(json.dumps(result, indent=2))
            print("start: already at right/lower_center; fresh readback confirmed", flush=True)
            return result
    speed = runtime_settings()["movel_speed_mm_s"]
    print(f"{stage}: MoveL{speed} to right/lower_center", flush=True)
    plan = rpc("saved_pose_prepare", dict(pose_id="right/lower_center",
               control_mode="JAKA_MOVEL", linear_speed_mm_s=speed))
    (out / (stage + "-lower-center-plan.json")).write_text(json.dumps(plan, indent=2))
    execute_prepared(plan)
    return plan


@timed_stage("GRIP")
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
    result = subprocess.run(["ldd", "-r", str(HERE / "withdraw_flow_tcp")],
                            env=env, text=True, capture_output=True, check=True)
    output = result.stdout + result.stderr
    if ("undefined symbol" in output or "not found" in output
            or "libjakaAPI.so => /home/yikun/JAKA/lib/libjakaAPI.so" not in output):
        raise RuntimeError("JAKA library check failed: " + output)
    print("JAKA native library check PASS", flush=True)


def instrument_detection(client):
    """Time existing adapter methods without changing transport or retry behavior."""
    timings = {}
    for name, key in (("_connect", "connect_s"), ("_exchange", "exchange_s"),
                      ("_parse_pose", "parse_s")):
        original = getattr(client, name, None)
        if not callable(original):
            continue
        def timed(*args, _original=original, _key=key, **kwargs):
            begin = time.monotonic()
            try:
                return _original(*args, **kwargs)
            finally:
                timings[_key] = timings.get(_key, 0.0) + time.monotonic()-begin
        setattr(client, name, timed)
    return timings


PROFILE = None  # Bound by dmp_v2.run for one worker process


@timed_stage("DMP_EPIC_SCAN")
def scan_slot(number, out=None, *, action="F"):
    settings = runtime_settings()
    config = load("config/system.json")
    client, slot, profile_name = bind(config["epic"], action)
    epic_id = client.profiles[profile_name].object_id
    if slot["offset_frame"] != "DETECTION":
        raise ValueError("Expected DETECTION slot offset")
    mount = load("config/robot_world.json")["arms"]["right"]
    base = transform_xyz_rpy(mount["base_xyz_m"], mount["base_rpy_rad"])
    offset = slot["offset_m_rad"]
    offset_T = transform_xyz_rpy(offset[:3], offset[3:])
    client.detection_max_attempts = 1
    timings = instrument_detection(client)
    record = dict(schema_version=2, policy="RECENT_THREE_LATEST_MATCH_V1",
                  slot_number=number, slot=slot, settings=settings, mount=mount,
                  base_to_body=base.tolist(), detection_to_slot=offset_T.tolist(),
                  profile=vars(client.profiles[profile_name]),
                  samples=[], comparisons=[], state="SCANNING")
    seen_ids = set()
    started = time.monotonic()
    def save():
        record["total_elapsed_s"] = time.monotonic()-started
        if out is not None:
            path = out / "detection-pairs.json"
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(record, indent=2, ensure_ascii=False))
            temp.replace(path)
    save()
    try:
        for index in range(1, settings["detection_max_samples"]+1):
            tick = time.monotonic()
            timings.clear()
            sample = dict(index=index, started_at_unix=time.time(), state="REQUESTING")
            record["samples"].append(sample)
            save()
            try:
                detection = detection_dict(client._detect_profile(
                    profile_name, f"{client.profiles[profile_name].purpose}:dmp_tray_id{epic_id}"))
            finally:
                sample["request_elapsed_s"] = time.monotonic()-tick
                sample["timings"] = dict(timings)
                if "exchange_s" in timings:
                    sample["timings"]["send_receive_wait_s"] = max(0.0, timings["exchange_s"]-timings.get("connect_s", 0))
                # Exposure and inference are server-internal; not separately measurable here.
            sample["detection"] = detection
            transform_begin = time.monotonic()
            try:
                request_id = detection.get("request_id")
                if not request_id or request_id in seen_ids:
                    raise ValueError("DETECTION_REQUEST_ID_NOT_FRESH")
                seen_ids.add(request_id)
                if not detection.get("success"):
                    raise ValueError(str(detection.get("error")))
                v = np.asarray(detection["pose"]["values"], dtype=float)
                if v.shape != (6,) or not np.isfinite(v).all():
                    raise ValueError("INVALID_DETECTION_POSE")
                target = base @ transform_xyz_rpy(v[:3], v[3:]) @ offset_T
                sample.update(state="VALID", target_body=target.tolist())
            except (ValueError, TypeError, KeyError) as error:
                sample.update(state="INVALID", error=str(error))
            sample["transform_validation_s"] = time.monotonic()-transform_begin
            save()
            if sample["state"] != "VALID":
                print(f"ID{epic_id} sample {index} invalid: {sample['error']}", flush=True)
                continue
            # Only the newest result can be selected. Failed requests age the window too.
            prior = record["samples"][max(0, index-3):index-1]
            for previous in reversed(prior):
                if previous["state"] != "VALID":
                    continue
                first = np.asarray(previous["target_body"])
                distance = float(np.linalg.norm(first[:3,3]-target[:3,3])*1000)
                angle = float(np.degrees(Rotation.from_matrix(first[:3,:3].T @ target[:3,:3]).magnitude()))
                passed = (distance <= settings["detection_pair_position_tolerance_mm"]+1e-9
                          and angle <= settings["detection_pair_rotation_tolerance_deg"]+1e-9)
                record["comparisons"].append(dict(previous=previous["index"], latest=index,
                    position_delta_mm=distance, rotation_delta_deg=angle, passed=passed))
                if passed:
                    record.update(state="PASS", selected_sample=index, matched_sample=previous["index"])
                    save()
                    print(f"ID{epic_id} samples {previous['index']}/{index} PASS: {distance:.3f}mm / {angle:.3f}deg; using latest {index}; total={record['total_elapsed_s']:.2f}s", flush=True)
                    return detection, slot, base, target
            print(f"ID{epic_id} sample {index}: awaiting consistent fresh observation", flush=True)
        raise RuntimeError("DETECTION_SAMPLES_EXHAUSTED: no latest match within recent 3 requests after 6 scans; see detection-pairs.json")
    except BaseException as error:
        record.update(state="FAILED", error=str(error) or type(error).__name__)
        save()
        raise


def run_fetch(args):
    global _TIMING_DIR
    execute = args.execute
    slot_id = PROFILE["slot"]
    code = PROFILE["function"]
    height_mm = clearance_mm()
    env = native_environment()
    os.environ.update(env)
    check_native(env)
    if args.check_runtime:
        return
    out = Path(os.environ["ARES_DRYER_RUN_OUTPUT"]) if os.environ.get("ARES_DRYER_RUN_OUTPUT") else ROOT / f"worklog/evidence/{code}" / str(time.time_ns())
    out.mkdir(parents=True)
    _TIMING_DIR = out
    stage = "START"
    try:
        stage = "SCAN_ID11"
        detection, slot, base, grasp = scan_slot(args.slot, out)
        route = slot_path(args.slot, grasp)
        pre, back = route['pre'], route['back_body']
        if route["profile"]["name"] != ROUTE:
            raise RuntimeError("AD2F0_REQUIRES_AB1F1_SPECIALIZATION")
        (out / "slot-motion.json").write_text(json.dumps(geometry_record(route),indent=2))
        print("BODY mm: pregrasp / grasp", pre[:3, 3]*1000, grasp[:3, 3]*1000, flush=True)
        if not execute:
            (out / "preview.json").write_text(json.dumps(dict(function=code, revision=PROFILE["revision"],
                physical_motion=False, grasp_body=grasp.tolist(), pregrasp_body=pre.tolist()), indent=2))
            return
        limits = load("config/jaka_mini2_motion.site.json")
        (out / "inputs.json").write_text(json.dumps(dict(function=code, slot_number=args.slot, slot_id=slot_id, detection=detection, slot=slot, clearance_mm=height_mm, grasp_body=grasp.tolist(), pregrasp_body=pre.tolist()), indent=2))
        base_r = base[:3, :3].T
        values = [*(base_r @ (grasp[:3, 3] - base[:3, 3])*1000),
                  *(base_r @ [0, 0, 1]), *(base_r @ back), *limits["lower_rad"], *limits["upper_rad"], height_mm]
        path = out / "withdraw.txt"
        path.write_text(" ".join(map(str, values)))
        stage = "OPEN_PREGRASP_ADVANCE_CLOSE"
        print(json.dumps(dict(progress="START", stage=stage)), flush=True)
        move_sequence([pre, grasp], out, "pregrasp-advance-close", grippers=[
            dict(before_segment=0,position_raw=400),dict(before_segment=2,position_raw=0)])
        stage = "LIFT_WITHDRAW_AND_LOWER_CENTER"
        print(json.dumps(dict(progress="START", stage=stage)), flush=True)
        lower = lower_center_target()
        lower_base = np.linalg.inv(base) @ lower
        lower_values = [*(lower_base[:3,3]*1000), *Rotation.from_matrix(lower_base[:3,:3]).as_euler("xyz"), runtime_settings()["movel_speed_mm_s"]]
        native_text = " ".join(map(str,values+lower_values))
        if route['profile']['name'] == 'LEFT_DIAGONAL':
            # Extra displacement is expressed in JAKA base; yaw rotates about BODY up.
            native_text += " SPECIALIZATION_V1 " + " ".join(map(str,
                [*(base_r @ route['extra_body_m']*1000),route['yaw_delta_rad']]))
        path.write_text(" ".join(map(str, ["DRYER_TCP_PLAN_V2", TOOL.arm, TOOL.controller_ip,
                                         TOOL.slot, *TOOL.flange_xyz_mm_rpy_rad, native_text])))

        (out / "finish-lower-center-target.json").write_text(json.dumps(dict(target_body=lower.tolist(),speed_mm_s=runtime_settings()["movel_speed_mm_s"]),indent=2))
        if not _LAST_PLAN_ID:
            raise RuntimeError("WITHDRAW_REQUIRES_OWNED_PRECEDING_PLAN")
        stop = ROOT / "worklog/evidence/manual-pose" / _LAST_PLAN_ID / "stop.request"
        subprocess.run([str(HERE / "withdraw_flow_tcp"), str(path)], check=True,
                       env=dict(env, ARES_R_ABORT_FILE=str(stop), ARES_DRYER_PLAN_ID=_LAST_PLAN_ID))
        plan = dict(plan_id=None)
        (out / "result.json").write_text(json.dumps(dict(
            success=True, revision=PROFILE["revision"], state="HOLD_LOWER_CENTER", function=code, slot_number=args.slot, slot_id=slot_id,
            plan_id=plan["plan_id"], completed_at_unix=time.time()), indent=2))
        print(f"{code} 专机料盘取料结束，已到 right/lower_center，夹爪保持闭合。", flush=True)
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
    global _TIMING_DIR
    slot_id = PROFILE["slot"]
    code = PROFILE["place_function"]
    out = Path(os.environ["ARES_DRYER_RUN_OUTPUT"]) if os.environ.get("ARES_DRYER_RUN_OUTPUT") else ROOT / f"worklog/evidence/{code}" / str(time.time_ns())
    out.mkdir(parents=True)
    _TIMING_DIR = out
    record = dict(function=code, slot_number=args.slot, slot_id=slot_id, status="CANDIDATE", revision=PROFILE["place_revision"], approach_backend="JAKA_MOVEL", approach_speed_mm_s=runtime_settings()["movel_speed_mm_s"], events=[])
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
        d, slot, base, grasp = scan_slot(args.slot, out, action="P")
        record["detection"] = d
        route = slot_path(args.slot, grasp)
        if route["profile"]["name"] != ROUTE:
            raise RuntimeError("AD2P0_REQUIRES_AB1P1_SPECIALIZATION")
        above, retreat = route['above'], route['retreat']
        record.update(slot=slot, motion_profile=route['profile'],
                      targets=geometry_record(route))
        save()
        print(json.dumps(record["targets"]), flush=True)
        if not args.execute:
            record["state"] = "DETECTED_NO_MOTION"
            save()
            return
        for name, action in [
            ("PLACE_RELEASE_RETREAT_LOWER_CENTER", lambda:move_sequence(
                route["place_approach"]+[retreat,lower_center_target()],out,"place-release-retreat",
                grippers=[dict(before_segment=len(route["place_approach"]),position_raw=400)])),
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
