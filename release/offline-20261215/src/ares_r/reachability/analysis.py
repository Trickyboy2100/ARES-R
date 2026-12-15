"""Station inputs, route adapters and pure BODY-frame what-if calculations."""

import json
import math
import re
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .kinematics import home, map_mask, stage_detail

DRYER = json.loads(Path(__file__).with_name("dryer.json").read_text(encoding="utf-8"))
SLOTS = ["左上", "上中", "右上", "左下", "下中", "右下"]
BLOCKS = [
    {
        "id": f"RB{(n - 1) % 3 + 1}{a}{n}",
        "name": f"{n} 号 · {SLOTS[n - 1]}",
        "kind": a,
        "slot": n,
    }
    for n in range(1, 7)
    for a in "FP"
]
REFERENCES = {r["id"]: r for r in DRYER["presets"] + DRYER["samples"]}
LIMITS = {"x": (-200, 200), "y": (-200, 200), "yaw": (-20, 20), "height": (-100, 100)}
EXAMPLE = {
    "id": "EXAMPLE",
    "name": "示例工装（合成）",
    "reference": "示例标记",
    "pose": [700, -210, 940, -90, 0, -90],
    "blocks": [
        {
            "id": "EXAMPLE_F",
            "name": "示例取料",
            "kind": "F",
            "steps": [
                {
                    "name": "预抓",
                    "frame": "anchor",
                    "pose": [0, 0, -55, 0, 0, 0],
                    "height": True,
                },
                {
                    "name": "到达目标",
                    "frame": "anchor",
                    "pose": [0, 0, 0, 0, 0, 0],
                    "height": True,
                },
                {
                    "name": "抬升",
                    "frame": "anchor",
                    "pose": [0, -70, 0, 0, 0, 0],
                    "height": True,
                },
            ],
        }
    ],
}


def catalog():
    return {
        "station": {
            k: DRYER[k]
            for k in ("id", "name", "reference", "source", "presets", "samples")
        },
        "blocks": BLOCKS,
        "example": EXAMPLE,
        "limits": LIMITS,
        "model": "右臂 TCP15 · lower_center",
    }


def require(cond, why):
    if not cond:
        raise ValueError(why)


def number(v, lo, hi):
    require(type(v) in (float, int) and lo <= v <= hi, "数值缺失、非有限或超出范围")
    return float(v)


def vector(values):
    require(
        isinstance(values, list) and len(values) == 6, "位姿需要 XYZ mm、RPY ° 六个数"
    )
    for i, x in enumerate(values):
        limit = 2500 if i < 3 else 360
        number(x, -limit, limit)
    return values


def text(v):
    require(isinstance(v, str) and 0 < len(v.strip()) <= 60, "名称为空或过长")
    return v


def custom_station(spec):
    require(isinstance(spec, dict), "工位配置应为 JSON 对象")
    for k in ["name", "id", "reference"]:
        text(spec.get(k))
    require(spec["id"] != "B", "B 为内置工位编号")
    vector(spec.get("pose"))
    blocks = spec.get("blocks")
    require(
        isinstance(blocks, list) and 1 <= len(blocks) <= 24, "工位应包含 1–24 项功能"
    )
    ids = set()
    for b in blocks:
        require(
            isinstance(b, dict) and b.get("kind") in ["F", "P", "U"],
            "功能类型须为 F、P 或 U",
        )
        code = text(b.get("id"))
        require(
            re.fullmatch(r"[A-Za-z0-9_-]+", code) and code not in ids,
            "编号重复或不合法",
        )
        ids.add(code)
        text(b.get("name"))
        steps = b.get("steps")
        require(
            isinstance(steps, list) and 1 <= len(steps) <= 12, "每项需要 1–12 个步骤"
        )
        for s in steps:
            require(
                isinstance(s, dict) and s.get("frame") in ["anchor", "body"],
                "步骤坐标系仅支持 anchor 或 body",
            )
            text(s.get("name"))
            vector(s.get("pose"))
            require(type(s.get("height", False)) == bool, "高度联动须为布尔值")
            require(
                s["frame"] == "anchor" or not s.get("height"),
                "BODY 固定点不可联动工装高度",
            )
    return spec


def transform(p):
    t = np.eye(4)
    t[:3, :3] = Rotation.from_euler("xyz", p[3:], degrees=True).as_matrix()
    t[:3, 3] = np.array(p[:3]) * 0.001
    return t


def relative(ref, x, y, yaw):
    # Base translates along the original BODY axes, then rotates about its new origin.
    inv = Rotation.from_euler("z", -yaw, degrees=True).as_matrix()
    t = ref.copy()
    t[:3, :3] = inv @ ref[:3, :3]
    t[:3, 3] = inv @ (ref[:3, 3] - np.array([x, y, 0.0]) * 0.001)
    return t


def dryer_route(block, ref, h, layout):
    n = block["slot"]
    offset = DRYER["offsets"][str(n if layout == "R48" else 5)]
    target = ref @ np.asarray(offset)
    if layout == "aligned":
        lateral = np.cross([0, 0, 1.0], target[:3, 2])
        lateral /= np.linalg.norm(lateral)
        target[:3, 3] += (1 - ((n - 1) % 3)) * 0.16 * lateral
        if n <= 3:
            target[2, 3] += 0.17633
    if n <= 3:
        target[2, 3] += h * 0.001
    pre = target.copy()
    pre[:3, 3] -= 0.055 * target[:3, 2]
    above = target.copy()
    above[2, 3] += 0.070
    back = -target[:3, 2].copy()
    back[2] = 0
    travel = 0.1 * back / np.linalg.norm(back)
    clear = above.copy()
    if n in [1, 4]:
        travel[1] -= 0.1
        yaw = math.atan2(-travel[1], -travel[0]) - math.atan2(-back[1], -back[0])
        clear[:3, :3] = Rotation.from_euler("z", yaw).as_matrix() @ target[:3, :3]
    clear[:3, 3] += travel
    if n == 2:
        clear = np.asarray(DRYER["transit"])
    mode = "adaptive" if n in [1, 2, 4] else "standard"
    if block["kind"] == "F":
        return [
            ("预抓取", pre, True, "linear"),
            ("前伸至抓取点", target, True, "linear"),
            ("垂直抬升", above, True, mode),
            ("固定中转" if n == 2 else "后撤", clear, n != 2, mode),
        ]
    route = []
    if n <= 4:
        route.append(("固定中转" if n == 2 else "进入净空点", clear, n != 2, "linear"))
    if n == 2:
        route.append(("反向中转", above, True, "adaptive"))
    return route + [
        ("复核正上方" if n == 2 else "预放置", above, True, "linear"),
        ("垂直下降", target, True, "linear"),
        ("释放后退出", pre, True, "linear"),
    ]


def route_for(block, ref, h, layout):
    if layout == "custom":
        route = []
        for step in block["steps"]:
            v = transform(step["pose"])
            anchored = step["frame"] == "anchor"
            if anchored:
                v = ref @ v
            if step.get("height"):
                v[2, 3] += h * 0.001
            route.append((step["name"], v, anchored, "linear"))
    else:
        route = dryer_route(block, ref, h, layout)
    route.append(("返回 lower_center", home, False, "linear"))
    return route


def analyze_block(block, ref, h, layout):
    route = route_for(block, ref, h, layout)
    stages = stage_detail(route)
    if layout != "custom" and block["slot"] == 2:
        goal = route[1 if block["kind"] == "F" else -3][1]
        gap = (goal[:3, 3] - np.asarray(DRYER["transit"])[:3, 3]) @ goal[:3, 2]
        if gap < 0.055:
            stages[3 if block["kind"] == "F" else 0]["reasons"].append(
                "固定中转后撤投影不足"
            )
    reach = min(x["reach"] for x in stages)
    center = min(x["center"] for x in stages)
    joint = min(x["joint"] for x in stages)
    first = next((x for x in stages if x["reasons"]), None)
    state = 0 if first else (1 if reach < 10 or joint < 10 or center < 12 else 2)
    return {
        "id": block["id"],
        "status": state,
        "reach": reach,
        "joint": joint,
        "center": center,
        "reason": (first["name"] + " · " + first["reasons"][0]) if first else "",
        "stages": stages,
    }


def analyze(body):
    require(
        isinstance(body, dict)
        and not set(body)
        - {"station", "reference", "layout", "block", "task", "group", *LIMITS},
        "仅接受离线分析参数",
    )
    p = {k: number(body.get(k, 0), *bounds) for k, bounds in LIMITS.items()}
    layout = body.get("layout", "R48")
    if "station" in body:
        spec = custom_station(body["station"])
        blocks = spec["blocks"]
        base_pose = spec["pose"]
        layout = "custom"
    else:
        require(layout in ("R48", "aligned"), "未知布局")
        key = body.get("reference", "M")
        require(isinstance(key, str) and key in REFERENCES, "无此参考样本")
        base_pose = REFERENCES[key]["pose"]
        blocks = BLOCKS
    ref0 = transform(base_pose)
    ref = relative(ref0, p["x"], p["y"], p["yaw"])
    selected = next(
        (b for b in blocks if b["id"] == body.get("block", blocks[0]["id"])), None
    )
    require(selected is not None, "该工位未配置此功能")
    task = body.get("task", "detail")
    if task == "map":
        group = body.get("group", [selected["id"]])
        available = {b["id"]: b for b in blocks}
        require(
            isinstance(group, list)
            and 1 <= len(group) <= 12
            and all(isinstance(k, str) and k in available for k in group)
            and len(set(group)) == len(group),
            "共用点位需选择 1–12 个不同的有效功能编号",
        )
        origin = relative(ref0, 0, 0, p["yaw"])
        axis = list(range(-200, 201, 10))
        delta = np.array([[-x, -y, 0] for y in axis for x in axis]) * 0.001
        shifts = delta @ Rotation.from_euler("z", p["yaw"], degrees=True).as_matrix()
        values = np.full(len(delta), 2, dtype=int)
        for code in group:
            route = route_for(available[code], origin, p["height"], layout)
            # Intersect valid cells, retaining the weakest classification.
            remaining = values > 0
            if not remaining.any():
                break
            values[remaining] = np.minimum(
                values[remaining], map_mask(route, shifts[remaining])
            )
        return {
            "axis": axis,
            "values": values.tolist(),
            "id": selected["id"],
            "group": group,
        }
    if task == "sweep":
        out = {}
        for var, values in [("yaw", range(-15, 16, 3)), ("height", range(-30, 31, 5))]:
            out[var] = []
            for v in values:
                args = dict(p, **{var: v})
                r = analyze_block(
                    selected,
                    relative(ref0, args["x"], args["y"], args["yaw"]),
                    args["height"],
                    layout,
                )
                out[var].append(
                    {
                        "value": v,
                        "status": r["status"],
                        "joint": r["joint"],
                        "reason": r["reason"],
                    }
                )
        return out
    require(task == "detail", "不支持此分析类型")
    result = []
    for b in blocks:
        r = analyze_block(b, ref, p["height"], layout)
        result.append(dict(r, name=b["name"], kind=b["kind"]))
    # A left multiplication by Rz(-yaw) leaves the supplied roll/pitch unchanged,
    # including at gimbal lock where extracting Euler angles would be ambiguous.
    pose = [
        *(ref[:3, 3] * 1000),
        *base_pose[3:5],
        (base_pose[5] - p["yaw"] + 180) % 360 - 180,
    ]
    return {
        "pose": np.round(pose, 3).tolist(),
        "blocks": result,
        "params": p,
        "layout": layout,
        "reference": body.get("reference") if layout != "custom" else spec["id"],
        "offline": True,
    }
