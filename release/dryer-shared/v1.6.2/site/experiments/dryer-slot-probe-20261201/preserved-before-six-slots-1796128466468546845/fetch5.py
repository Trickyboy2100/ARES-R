"""ID3 -> slot 5 -> approach -> grasp -> rounded lift and retreat."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import numpy as np
from scipy.spatial.transform import Rotation
from slot_parameters import clearance_mm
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
        stable = stable + 1 if previous is not None and np.max(np.abs(current-previous)) < .00015 else 0
        if stable >= 3:
            return
        previous = current
        time.sleep(.15)
    raise RuntimeError("Right arm has not settled")


def move(target, mode, *, linear_speed_mm_s=20):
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
    except BaseException:
        if rpc("physical_status").get("plan_id") == plan["plan_id"]:
            rpc("operations_stop")
        raise


def move_low_center(out, stage):
    wait_stable()
    print(f"{stage}: MoveL80 to right/low_center", flush=True)
    plan = rpc("saved_pose_prepare", dict(pose_id="right/low_center",
               control_mode="JAKA_MOVEL", linear_speed_mm_s=80))
    (out / (stage + "-low-center-plan.json")).write_text(json.dumps(plan, indent=2))
    execute_prepared(plan)
    return plan


def grip(raw):
    result = rpc("manual_gripper", dict(arm="right", operation="set", position_raw=raw,
                 authorization="SET MANUAL GRIPPER", command_id=uuid.uuid4().hex))
    if result["state"] != "SUCCEEDED" or (raw and not result["target_reached"]):
        raise RuntimeError(str(result))
    return result["actual_raw"]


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--check-runtime", action="store_true",
                        help="Check native libraries only, without camera or controller access")
    args = parser.parse_args()
    execute = args.execute
    height_mm = clearance_mm()
    env = native_environment()
    os.environ.update(env)
    check_native(env)
    if args.check_runtime:
        return
    config = load("config/system.json")
    detection = detection_dict(EpicClient(config["epic"])._detect_profile(
        "right_place_rightmost", "place:dryer_shared_slot"))
    if not detection["success"]:
        raise RuntimeError(str(detection["error"]))
    slot = load("worklog/runtime/operations/state.json")["dryer"]["slots"]["lower_middle"]
    if slot["offset_frame"] != "DETECTION":
        raise ValueError("Expected DETECTION slot offset")
    mount = load("config/robot_world.json")["arms"]["right"]
    base = transform_xyz_rpy(mount["base_xyz_m"], mount["base_rpy_rad"])
    v, o = detection["pose"]["values"], slot["offset_m_rad"]
    grasp = base @ transform_xyz_rpy(v[:3], v[3:]) @ transform_xyz_rpy(o[:3], o[3:])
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
    out = ROOT / "worklog/evidence/dryer-slot5-fetch" / str(time.time_ns())
    out.mkdir(parents=True)
    base_r = base[:3, :3].T
    values = [*(base_r @ (grasp[:3, 3] - base[:3, 3])*1000),
              *(base_r @ [0, 0, 1]), *(base_r @ back), *limits["lower_rad"], *limits["upper_rad"], height_mm]
    path = out / "withdraw.txt"
    path.write_text(" ".join(map(str, values)))
    grip(400)
    move(pre, "JAKA_MOVEL", linear_speed_mm_s=80)
    move(grasp, "JAKA_MOVEL")
    first = grip(0)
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
    subprocess.run([str(HERE / "withdraw"), str(path)], check=True, env=env)
    plan = move_low_center(out, "finish")
    (out / "result.json").write_text(json.dumps(dict(
        success=True, state="HOLD_LOW_CENTER", function="AB2F5",
        plan_id=plan["plan_id"], completed_at_unix=time.time()), indent=2))
    print("5号位取料结束，已到 right/low_center，夹爪保持闭合。", flush=True)


if __name__ == "__main__":
    main()
