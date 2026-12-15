"""The saved binding is immutable. Resolve its calibrated target at both boundaries."""
import json
from .tcp_profile import load_site_tcp, rebind_saved_record, xyz_rpy_matrix


def reset_target(site, pose_id, *, profile=None, poses=None):
    from scipy.spatial.transform import Rotation

    from ares_r.motion.saved_pose_controls import catalog

    if poses is None:
        poses = catalog(site)['poses']
    row = next((item for item in poses if item['pose_id'] == pose_id), None)
    if not row or not row.get('available'):
        raise ValueError(f'ARES_TCP_SAVED_POSE_NOT_AVAILABLE: {pose_id}')
    source = json.loads((site / row['source']).read_text())['poses']
    recorded = source.get(pose_id)
    if recorded is None and row['name'] == 'front_high':
        recorded = source.get(f'{row["arm"]}/front_{row["arm"]}_high_axes_aligned')
    if recorded is None or 'tool_mm_rad' not in recorded:
        raise ValueError(f'ARES_TCP_SAVED_FRAME_UNVERIFIED: {pose_id}')
    if str(recorded['revision']) != str(row['revision']) or recorded['tool_id'] != row['tool_id']:
        raise ValueError(f'ARES_TCP_SAVED_POSE_CHANGED: {pose_id}')
    recorded = {**recorded, 'T_body_tcp': xyz_rpy_matrix(row['target_body_m_rad'])}
    tool = (profile or load_site_tcp(site)).tool(row['arm'])
    matrix = rebind_saved_record(recorded, tool)['T_body_tcp']
    orientation = Rotation.from_matrix([line[:3] for line in matrix[:3]]).as_euler('xyz')
    target = [line[3] for line in matrix[:3]] + orientation.tolist()
    return row, target


def verify_wide_target(site, body, actual, controller_ip):
    from .saved_pose_controls import catalog, LEGACY_MAX_SPEEDS
    binding = body.get('saved_pose_binding')
    speed_key = {'JAKA_MOVEL': 'linear_speed_mm_s', 'JAKA_MOVEJ': 'joint_speed_rad_s'}.get(body.get('control_mode'))
    if (not speed_key or not isinstance(binding, dict)
            or body.get('saved_pose_speed_profile') != 'WIDE_V1'
            or any(key in body for key in ('jog', 'sequence_body_poses', 'joint_preset'))
            or body.get('slot_ros_owner') or body.get('demo_console_token')
            or (body.get('frame'), body.get('translation_unit'), body.get('rotation_unit')) != ('BODY', 'm', 'rad')):
        raise ValueError('MANUAL_WIDE_SPEED_REQUIRES_SAVED_POSE')
    available = catalog(site)
    speed = body.get(speed_key)
    if type(speed) not in (int, float) or not LEGACY_MAX_SPEEDS[speed_key] < speed <= available[speed_key]['max']:
        raise ValueError('SPEED_OUT_OF_RANGE')
    profile = load_site_tcp(site)
    saved, target = reset_target(site, binding.get('pose_id'), profile=profile, poses=available['poses'])
    if saved != binding or saved['arm'] != body.get('arm') or target != body.get('pose'):
        raise ValueError('MANUAL_WIDE_SPEED_REQUIRES_SAVED_POSE')
    profile.tool(saved['arm']).require(dict(actual, controller_ip=controller_ip))
