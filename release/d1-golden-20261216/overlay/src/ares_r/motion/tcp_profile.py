"""One site TCP contract for both arms. Coordinates use metres and radians internally."""

from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation


PROFILE_PATH = Path('config/jaka_tcp.site.json')
POSITION_TOLERANCE_MM = 0.001
ORIENTATION_TOLERANCE_RAD = 1e-5


def xyz_rpy_matrix(pose, *, mm=False):
    values = np.asarray(pose, dtype=float)
    if values.shape != (6,) or not np.isfinite(values).all():
        raise ValueError('TCP_POSE_REQUIRES_SIX_FINITE_VALUES')
    matrix = np.eye(4)
    matrix[:3, :3] = Rotation.from_euler('xyz', values[3:]).as_matrix()
    matrix[:3, 3] = values[:3] / 1000 if mm else values[:3]
    return matrix


def calibration_error(actual_pose, expected_pose):
    actual = xyz_rpy_matrix(actual_pose, mm=True)
    expected = xyz_rpy_matrix(expected_pose, mm=True)
    distance_mm = float(np.linalg.norm(expected[:3, 3] - actual[:3, 3]) * 1000)
    angle_rad = float(Rotation.from_matrix(expected[:3, :3].T @ actual[:3, :3]).magnitude())
    return distance_mm, angle_rad


def calibration_matches(actual_pose, expected_pose):
    distance_mm, angle_rad = calibration_error(actual_pose, expected_pose)
    return distance_mm <= POSITION_TOLERANCE_MM and angle_rad <= ORIENTATION_TOLERANCE_RAD


def rigid_pose(value):
    matrix = np.asarray(value, dtype=float)
    if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
            or not np.allclose(matrix[3], [0, 0, 0, 1], atol=1e-8, rtol=0)):
        raise ValueError('TCP_RIGID_TARGET_REQUIRED')
    basis = matrix[:3, :3]
    if (not np.allclose(basis.T @ basis, np.eye(3), atol=1e-6, rtol=0)
            or not np.isclose(np.linalg.det(basis), 1, atol=1e-6, rtol=0)):
        raise ValueError('TCP_RIGID_TARGET_REQUIRED')
    return matrix


@dataclass(frozen=True)
class Tool:
    arm: str
    controller_ip: str
    slot: int
    flange_xyz_mm_rpy_rad: tuple

    @property
    def flange_from_tcp(self):
        return xyz_rpy_matrix(self.flange_xyz_mm_rpy_rad, mm=True)

    def require(self, snapshot):
        if snapshot.get('controller_ip') != self.controller_ip:
            raise RuntimeError(f'ARES_TCP_CONTROLLER_MISMATCH: {self.arm}')
        if snapshot.get('tool_id') != self.slot:
            raise RuntimeError(f'ARES_TCP_ID_MISMATCH: {self.arm} expected={self.slot} '
                               f'actual={snapshot.get("tool_id")}')
        distance_mm, angle_rad = calibration_error(snapshot.get('tool_mm_rad'), self.flange_xyz_mm_rpy_rad)
        if distance_mm > POSITION_TOLERANCE_MM or angle_rad > ORIENTATION_TOLERANCE_RAD:
            raise RuntimeError(f'ARES_TCP_CALIBRATION_MISMATCH: {self.arm} slot={self.slot} '
                               f'position_mm={distance_mm:.6f} rotation_rad={angle_rad:.8f}')
        return snapshot

    def rebase_saved_pose(self, body_from_old_tcp, flange_from_old_tcp_mm_rad):
        """Change the frame used to express a taught target, preserving the flange pose."""
        old_tool = xyz_rpy_matrix(flange_from_old_tcp_mm_rad, mm=True)
        return rigid_pose(body_from_old_tcp) @ np.linalg.inv(old_tool) @ self.flange_from_tcp


@dataclass(frozen=True)
class SiteTcp:
    revision: str
    left: Tool
    right: Tool

    def tool(self, arm):
        if arm not in ('left', 'right'):
            raise ValueError(f'ARES_TCP_UNKNOWN_ARM: {arm}')
        return getattr(self, arm)

    def read(self, root, arms):
        """Read and validate the currently selected tool. No controller writes."""
        from .mirror_native import snapshot

        binary = Path(root) / 'native/jaka_joint_mirror'
        return {arm: self.tool(arm).require(snapshot(binary, arm)) for arm in arms}


def load_site_tcp(root):
    data = json.loads((Path(root) / PROFILE_PATH).read_text())
    if set(data['arms']) != {'left', 'right'} or not data['revision']:
        raise ValueError('ARES_TCP_TWO_ARMS_AND_REVISION_REQUIRED')

    def parse(arm):
        row = data['arms'][arm]
        pose = tuple(row['flange_xyz_mm_rpy_rad'])
        slot = row['slot']
        if type(slot) is not int or not 1 <= slot <= 15:
            raise ValueError(f'ARES_TCP_INVALID_SLOT: {arm}')
        xyz_rpy_matrix(pose, mm=True)
        return Tool(arm, row['controller_ip'], slot, pose)

    left, right = parse('left'), parse('right')
    if not left.controller_ip or not right.controller_ip or left.controller_ip == right.controller_ip:
        raise ValueError('ARES_TCP_CONTROLLER_IDENTITIES_REQUIRED')
    return SiteTcp(data['revision'], left, right)


def rebind_saved_record(record, tool):
    if record.get('arm', tool.arm) != tool.arm:
        raise ValueError(f'ARES_TCP_SAVED_ARM_MISMATCH: {tool.arm}')
    if calibration_matches(record['tool_mm_rad'], tool.flange_xyz_mm_rpy_rad):
        matrix = rigid_pose(record['T_body_tcp'])
    else:
        matrix = tool.rebase_saved_pose(record['T_body_tcp'], record['tool_mm_rad'])
    return {**record, 'tool_id': tool.slot, 'tool_mm_rad': list(tool.flange_xyz_mm_rpy_rad),
            'T_body_tcp': matrix.tolist()}
