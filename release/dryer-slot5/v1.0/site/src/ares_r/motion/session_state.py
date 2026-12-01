"""Fresh task telemetry from the SDK sessions that already own the controllers.

Never opens a competing SDK reader or weakens the canonical read lease.
"""
import copy
import json
import time
from pathlib import Path
import numpy as np
from .se3 import pose_mm_rad_to_matrix
from .stage_motion import digest
from ..perception.robot_collision import transform_xyz_rpy


class SessionRobotState:
    def __init__(self, root, sessions):
        self.root = Path(root)
        self.sessions = dict(sessions)
        if not self.sessions or any(side != session.arm for side, session in self.sessions.items()):
            raise ValueError('SESSION_ARM_IDENTITY_MISMATCH')

    def telemetry(self):
        world = json.loads((self.root / 'config/robot_world.json').read_text())['arms']
        arms = {}
        for side, session in self.sessions.items():
            row = session.snapshot(side)
            if row.get('controller_health_passed') is not True:
                raise ValueError('SESSION_HEALTH_NOT_CONFIRMED')
            arm = world[side]
            T = transform_xyz_rpy(arm['base_xyz_m'], arm['base_rpy_rad']) @ np.asarray(pose_mm_rad_to_matrix(row['tcp_mm_rad']))
            # These predicates were individually checked by native sample().
            status = dict(enabled=True, powered_on=True, errcode=0,
                emergency_stop=False, protective_stop=False, on_soft_limit=False,
                drag_mode=False, in_position=row['in_position'],
                diagnostics_scope='FRESH_SHARED_NATIVE_CHECKED_HEALTH')
            arms[side] = dict(joints_rad=row['actual_rad'], T_body_tcp=T.tolist(),
                position_m=T[:3, 3].tolist(), tool_id=row['tool_id'],
                controller_status=status, source='LIVE_SHARED_SDK_SESSION',
                captured_at_unix=row['captured_at_unix'], session_id=session.session_id)
        return dict(captured_at_unix=time.time(), arms=arms, errors={})

    def tool_binding(self, side, reference=None):
        row = self.sessions[side].snapshot(side)
        tool = dict(tool_id=row['tool_id'], pose_mm_rad=row['tool_mm_rad'])
        raw = copy.deepcopy(tool)
        if reference is not None:
            previous = reference['tool_data']
            # Python and C++ SDKs differ by ~2.5e-8 rad on the same tool.
            # Preserve the existing revision only after an explicit fresh
            # numerical equivalence check. Never hide a changed tool definition.
            if (digest(previous) != reference['tool_revision'] or
                    previous['tool_id'] != tool['tool_id'] or
                    not np.allclose(previous['pose_mm_rad'], tool['pose_mm_rad'], atol=1e-7, rtol=0)):
                raise ValueError('SESSION_TOOL_DEFINITION_CHANGED')
            tool = copy.deepcopy(previous)
        return dict(tool_data=tool, tool_revision=digest(tool),
                    raw_native_tool_data=raw, captured_at_unix=row['captured_at_unix'],
                    source='LIVE_SHARED_SDK_SESSION')
