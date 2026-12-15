"""Analytic screening for ARES-R's right MiniCobo with TCP15, BODY transforms in metres."""

import json
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

# Frozen offline model. Do not query an active controller to fill missing data.
model = json.loads(Path(__file__).with_name("model.json").read_text(encoding="utf-8"))
base, tool, origins, centers, half, lo, hi, qs0, home = (
    np.asarray(model[k])
    for k in (
        "base",
        "tool",
        "axes",
        "centers",
        "half",
        "lower",
        "upper",
        "seeds",
        "home",
    )
)
inv_base = np.linalg.inv(base)
toolinv = np.linalg.inv(tool)
margin = math.radians(5)
branches = model["branches"]
# Historical FK max residual, rounded up. Diagnostic only.
REVIEW_MM = 2.31


def rot(z):
    c = np.cos(z)
    s = np.sin(z)
    a = np.zeros(z.shape + (3, 3))
    a[..., 0, 0] = c
    a[..., 0, 1] = -s
    a[..., 1, 0] = s
    a[..., 1, 1] = c
    a[..., 2, 2] = 1
    return a


A = np.round(origins[:, :3, :3])


def solutions(T):
    indices = list(range(len(qs0)))
    # Analytic screen with exact 90 degree joint axes. All paths start at the calibrated lower_center seeds.
    F = inv_base @ T @ toolinv
    v = F[..., :3, 3] - 0.1593 * F[..., :3, 2] - [0, 0, 0.187]
    x, y, z = np.moveaxis(v, -1, 0)
    radial = x * x + y * y - 0.006**2
    sign = np.sign(qs0[indices, 0]).reshape(-1, 1, 1)
    wrist = np.sign(qs0[indices, 4]).reshape(-1, 1, 1)
    l = sign * np.sqrt(np.maximum(radial, 0))
    j1 = np.arctan2(y, x) - np.arctan2(-0.006, l)
    c = (radial + z * z - 0.21**2 - 0.2105**2) / (2 * 0.21 * 0.2105)
    j3 = -sign * np.arccos(np.clip(c, -1, 1))
    j2 = np.arctan2(-l, z) - np.arctan2(0.2105 * np.sin(j3), 0.21 + 0.2105 * np.cos(j3))
    R = rot(j1) @ A[1] @ rot(j2) @ A[2] @ rot(j3) @ A[3]
    B = R.swapaxes(-1, -2) @ F[..., :3, :3]
    j5 = wrist * np.arccos(np.clip(B[..., 2, 2], -1, 1))
    j4 = np.arctan2(-wrist * B[..., 1, 2], -wrist * B[..., 0, 2])
    j6 = np.arctan2(-wrist * B[..., 2, 1], wrist * B[..., 2, 0])
    q = np.unwrap(np.stack([j1, j2, j3, j4, j5, j6], axis=-1), axis=-2)
    q += np.rint((qs0[indices, None, None, :] - q[:, :, :1, :]) / (2 * np.pi)) * (
        2 * np.pi
    )
    reach = np.sqrt(np.maximum(0, radial + z * z))
    dmin = np.sqrt(0.21**2 + 0.2105**2 + 2 * 0.21 * 0.2105 * np.cos(hi[2] - margin))
    bound = np.minimum(0.4205 - reach, reach - dmin) * 1000
    bound = np.where(radial > 0, bound, -1000)
    return q, bound


def middle(q):
    # BODY Y support function of each link box
    r = base[1, :3]
    y = base[1, 3]
    gap = 1
    for i in range(6):
        y = y + (r * origins[i, :3, 3]).sum(axis=-1)
        r = r @ A[i]
        c = np.cos(q[..., i])
        s = np.sin(q[..., i])
        r = np.stack(
            [
                r[..., 0] * c + r[..., 1] * s,
                r[..., 1] * c - r[..., 0] * s,
                np.broadcast_to(r[..., 2], c.shape),
            ],
            axis=-1,
        )
        for k in [6, 7] if i == 5 else [i + 1]:
            gap = np.minimum(
                gap, -0.07 - y - (r * centers[k] + np.abs(r) * half[k]).sum(axis=-1)
            )
    return gap * 1000


def interpolate(start, end, servo, coarse):
    distance = np.linalg.norm(end[:3, 3] - start[:3, 3]) * 1000
    rotation = Rotation.from_matrix(start[:3, :3].T @ end[:3, :3]).magnitude()
    if coarse:
        count = max(1, math.ceil(max(distance / 70, rotation / 0.28)))
    else:
        count = max(
            1,
            math.ceil(
                max(
                    distance / (2 if servo else 5),
                    rotation / (0.016 if servo else math.radians(1)),
                )
                - 1e-8
            ),
        )
    f = np.arange(1, count + 1) / count
    T = np.tile(np.eye(4), (count, 1, 1))
    T[:, :3, 3] = start[:3, 3] + f[:, None] * (end[:3, 3] - start[:3, 3])
    T[:, :3, :3] = Slerp(
        [0, 1], Rotation.from_matrix(np.stack([start[:3, :3], end[:3, :3]]))
    )(f).as_matrix()
    return T


def sample(route, coarse=False):
    """Translations of a virtual base are affine at fixed yaw, even along each segment."""
    ts, weights, spans = [home], [0.0], []
    for name, end, anchored, mode in route:
        seq = interpolate(ts[-1], end, mode != "linear", coarse)
        spans.append((name, len(ts) - 1, len(ts) + len(seq), mode))
        weights.extend(np.linspace(weights[-1], int(anchored), len(seq) + 1)[1:])
        ts.extend(seq)
    return np.array(ts), np.array(weights), spans


def measures(ts):
    q, bound = solutions(ts)
    gaps = np.degrees(np.minimum(hi - q, q - lo))
    mid = middle(q)
    return q, bound, gaps, mid


def stage_detail(route):
    ts, _, spans = sample(route)
    q, bound, gaps, mid = measures(ts[None])
    stages = []
    for name, first, last, mode in spans:
        sl = slice(first, last)
        g = gaps[:, 0, sl, :]
        worst = np.unravel_index(g.argmin(), g.shape)
        joint = float(g[worst])
        reach = float(bound[0, sl].min())
        center = float(mid[:, 0, sl].min())
        peak = float(np.degrees(np.abs(np.diff(q[:, 0, sl, :], axis=1))).max())
        reasons = []
        if reach < 0:
            reasons.append("腕心超出范围")
        if joint < 5:
            reasons.append("关节余量不足")
        if center <= REVIEW_MM:
            reasons.append("中线包络余量不足")
        if mode == "standard" and peak > 1.500001:
            reasons.append("标准段单步偏大")
        if last == len(ts) and np.abs(q[:, 0, -1, :] - q[:, 0, 0, :]).max() > 0.01:
            reasons.append("回位关节构型改变")
        stages.append(
            {
                "name": name,
                "xyz": np.round(ts[last - 1, :3, 3] * 1000, 2).tolist(),
                "joint": round(joint, 3),
                "axis": int(worst[2]) + 1,
                "branch": branches[worst[0]],
                "reach": round(reach, 3),
                "center": round(center, 3),
                "peak": round(peak, 3),
                "mode": mode,
                "reasons": reasons,
                "samples": last - first - 1,
            }
        )
    return stages


def map_mask(route, shifts):
    """0 outside, 1 marginal, 2 clear of geometric thresholds. No actuator I/O."""
    ts, weights, _ = sample(route, True)
    result = []
    for k in range(0, len(shifts), 64):
        window = shifts[k : k + 64]
        batch = np.tile(ts, (len(window), 1, 1, 1))
        batch[:, :, :3, 3] += weights[None, :, None] * window[:, None, :]
        q, b, g, m = measures(batch)
        reach = b.min(axis=1)
        joint = g.min(axis=(0, 2, 3))
        center = m.min(axis=(0, 2))
        jump = np.abs(q[:, :, -1] - q[:, :, 0]).max(axis=(0, 2)) > 0.01
        blocked = (reach < 0) | (joint < 5) | (center <= REVIEW_MM) | jump
        near = (reach < 10) | (joint < 10) | (center < 12)
        result.extend(np.where(blocked, 0, np.where(near, 1, 2)).tolist())
    return result
