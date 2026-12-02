"""AB2P5 candidate: current pose -> JAKA MoveL 80mm/s above slot -> descend -> release -> retreat55."""
import argparse
import json
import time
import numpy as np
from scipy.spatial.transform import Rotation
from fetch5 import ROOT, load, move, grip, rpc, move_low_center
from pregrasp import EpicClient, detection_dict, transform_xyz_rpy
from slot_parameters import clearance_mm

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    out = ROOT / "worklog/evidence/AB2P5" / str(time.time_ns())
    out.mkdir(parents=True)
    record = dict(function="AB2P5", status="CANDIDATE", revision="AB2P5_LOW_CENTER_LOOP_V3", approach_backend="JAKA_MOVEL", approach_speed_mm_s=80, events=[])
    def save():
        (out / "result.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
    try:
        if args.execute:
            event = dict(stage="START_LOW_CENTER", state="START", at_unix=time.time())
            record["events"].append(event)
            save()
            move_low_center(out, "start")
            event.update(state="PASS", completed_at_unix=time.time())
            save()
        config = load("config/system.json")
        d = detection_dict(EpicClient(config["epic"])._detect_profile(
            "right_place_rightmost", "place:dryer_shared_slot"))
        record["detection"] = d
        save()
        if not d["success"]:
            raise RuntimeError(str(d["error"]))
        slot = load("worklog/runtime/operations/state.json")["dryer"]["slots"]["lower_middle"]
        if slot["offset_frame"] != "DETECTION":
            raise ValueError("Expected DETECTION offset")
        mount = load("config/robot_world.json")["arms"]["right"]
        base = transform_xyz_rpy(mount["base_xyz_m"], mount["base_rpy_rad"])
        v, o = d["pose"]["values"], slot["offset_m_rad"]
        grasp = base @ transform_xyz_rpy(v[:3], v[3:]) @ transform_xyz_rpy(o[:3], o[3:])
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
            ("PLAN_TO_ABOVE", lambda:move(above,"JAKA_MOVEL",linear_speed_mm_s=80)),
            ("DESCEND_TO_SLOT", lambda:move(grasp,"JAKA_MOVEL")),
            ("RELEASE40", lambda:grip(400)),
            ("RETREAT55", lambda:move(retreat,"JAKA_MOVEL")),
            ("FINISH_LOW_CENTER", lambda:move_low_center(out, "finish")),
        ]:
            event = dict(stage=name,state="START",at_unix=time.time())
            record["events"].append(event)
            save()
            action()
            event.update(state="PASS",completed_at_unix=time.time())
            save()
        record["state"] = "COMPLETED"
        record["terminal_pose"] = "right/low_center"
        save()
        print("AB2P5 completed",flush=True)
    except BaseException as error:
        record.update(state="FAILED",error=str(error))
        save()
        raise

if __name__ == "__main__":
    main()
