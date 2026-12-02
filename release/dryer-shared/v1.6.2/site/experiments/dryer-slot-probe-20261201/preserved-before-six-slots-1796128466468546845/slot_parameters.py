import json
import math
from pathlib import Path

def clearance_mm():
    value = float(json.loads(Path(__file__).with_name("slot_parameters.json").read_text())["slot_clearance_height_mm"])
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Invalid slot clearance height")
    return value
