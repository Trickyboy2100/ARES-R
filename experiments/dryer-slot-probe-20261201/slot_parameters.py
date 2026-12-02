import json
import math
from pathlib import Path

def clearance_mm():
    value = float(json.loads(Path(__file__).with_name("slot_parameters.json").read_text())["slot_clearance_height_mm"])
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Invalid slot clearance height")
    return value


SLOT_KEYS = {1: "upper_left", 2: "upper_middle", 3: "upper_right",
             4: "lower_left", 5: "lower_middle", 6: "lower_right"}

def slot_key(number):
    if number not in SLOT_KEYS:
        raise ValueError("Slot must be 1..6")
    return SLOT_KEYS[number]

def function_code(action, number):
    slot_key(number)
    if action not in ("F", "P"):
        raise ValueError("Action must be F or P")
    station = (number - 1) % 3 + 1
    return f"AB{station}{action}{number}"


def runtime_settings():
    config = json.loads(Path(__file__).with_name("slot_parameters.json").read_text())
    bounds = {"movel_speed_mm_s": (0, 100), "gripper_readback_delay_s": (0, 5),
              "gripper_open_tolerance_raw": (0, 100),
              "detection_pair_position_tolerance_mm": (0, 50),
              "detection_pair_rotation_tolerance_deg": (0, 10)}
    for key, (low, high) in bounds.items():
        value = float(config[key])
        if not math.isfinite(value) or not low < value <= high:
            raise ValueError("Invalid dryer parameter: " + key)
    if config["detection_pair_max_groups"] != 3:
        raise ValueError("Expected exactly three maximum detection pairs")
    if config.get("detection_policy") != "RECENT_THREE_LATEST_MATCH_V1" or config.get("detection_max_samples") != 6:
        raise ValueError("Expected recent-three detection with maximum six samples")
    return config


def motion_profile(number):
    slot_key(number)
    config = runtime_settings()
    name = config["slot_motion_profiles"][str(number)]
    expected = "LEFT_DIAGONAL" if number in (1,4) else "UPPER_RETRACTED" if number in (2,3) else "STANDARD"
    if name != expected:
        raise ValueError("Slot motion profile mismatch")
    right_mm = float(config["left_column_right_shift_mm"])
    if not math.isfinite(right_mm) or right_mm != 100 or config["left_column_heading"] != "OPPOSITE_DIAGONAL":
        raise ValueError("Invalid left-column motion profile")
    return dict(name=name, right_shift_mm=right_mm if name=="LEFT_DIAGONAL" else 0,
                heading="OPPOSITE_DIAGONAL" if name=="LEFT_DIAGONAL" else "KEEP_GRASP")
