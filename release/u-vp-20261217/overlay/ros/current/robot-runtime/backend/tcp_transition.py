"""TCP15 candidate entry point for the existing R14 function registry."""

import json
import os

from ares_r.motion.tcp_profile import load_site_tcp, rebind_saved_record
from ares_r.motion.saved_pose_tcp import reset_target


def enabled():
    # Compatibility for callers in this calibrated release.
    return True


def require_route(site, code, revision=None):
    from ares_r.ros_function_interface import current_routes, require_current
    return require_current(current_routes(site)[1], code, revision)


def admit(site, row, readbacks=None):
    family = row['family']
    profile = load_site_tcp(site)
    arms = ('left', 'right') if family == 'dual_transfer' else ('right',)
    if readbacks is None:
        readbacks = profile.read(site, arms)
    else:
        for arm in arms:
            profile.tool(arm).require(readbacks[arm])
    return readbacks


def move_from_checked_pose(source, target, mode, speed=None, *, leg=None):
    """Call immediately after the caller validates the fresh start observation."""
    from scipy.spatial.transform import Rotation

    if speed is None:
        speed = source.runtime_settings()['movel_speed_mm_s']
    pose = [*target[:3, 3], *Rotation.from_matrix(target[:3, :3]).as_euler('xyz')]
    plan = source.rpc('manual_pose_prepare', dict(
        arm='right', frame='BODY', pose=pose, translation_unit='m', rotation_unit='rad',
        control_mode=mode, base_monitor_mode='BODY_LOCAL_SLAM_DIAGNOSTIC',
        native_velocity_rad_s=.12, native_acceleration_rad_s2=.10, linear_speed_mm_s=speed, **({'speed_leg':leg} if leg else {})))
    source.execute_prepared(plan)


def prepare_saved_pose(backend, body, ordinary_prepare):
    """Rebase a named target inside the existing saved-pose authorization path."""
    from pathlib import Path
    site = Path(backend.root)

    class Planner:
        def __getattr__(self, name):
            return getattr(backend, name)

        def manual_pose_prepare(self, request):
            saved, target = reset_target(site, body['pose_id'])
            if request['saved_pose_binding'] != saved:
                raise RuntimeError('ARES_TCP_SAVED_POSE_CHANGED')
            if request.get('saved_pose_speed_profile') not in (None, 'WIDE_V1'):
                raise ValueError('SAVED_POSE_UNKNOWN_SPEED_PROFILE')
            result = backend.manual_pose_prepare(dict(request, pose=target))
            require_prepared_tool(site, result)
            return result

    return ordinary_prepare(Planner(), body)


def transfer_targets(site, original):
    profile = load_site_tcp(site)
    return {**original, **{
        stage: {arm: rebind_saved_record(original[stage][arm], profile.tool(arm))
                for arm in ('left', 'right')}
        for stage in ('stow', 'restore')
    }}


def require_prepared_binding(site, plan):

    prepared_path = site / 'worklog/evidence/manual-pose' / plan['plan_id'] / 'prepare/prepared.json'
    prepared = json.loads(prepared_path.read_text())
    if prepared['manifest_hash'] != plan['manifest_hash']:
        raise RuntimeError('ARES_TCP_PREPARED_MANIFEST_CHANGED')
    binding = prepared['manifest']
    arm = binding['arm']
    if plan.get('arm', arm) != arm:
        raise RuntimeError('ARES_TCP_PREPARED_ARM_CHANGED')
    tool = load_site_tcp(site).tool(arm)
    tool.require(dict(binding['observation']['arms'][arm], controller_ip=binding['controller_ip']))
    return binding


def require_prepared_tool(site, plan):
    import math

    binding = require_prepared_binding(site, plan)
    arm = binding['arm']
    goal = binding['goal_joints_rad']
    limits = json.loads((site / 'config/jaka_mini2_motion.site.json').read_text())
    margin = limits['soft_limit_margin_rad']
    if len(goal) != 6 or not all(math.isfinite(q) and lo + margin <= q <= hi - margin
                               for q, lo, hi in zip(goal, limits['lower_rad'], limits['upper_rad'])):
        raise RuntimeError(f'ARES_TCP_RESET_IK_OUTSIDE_JOINT_MARGIN: {arm}')


def migration_inventory(site, manifest, rows):
    profile = load_site_tcp(site)
    blocks = []
    for spec in manifest['blocks']:
        code = spec['block_id']
        family = rows[code]['family']
        arms = ('left', 'right') if family == 'dual_transfer' else ('right',)
        blocks.append(dict(block_id=code, family=family,
                           tool_slots={arm: profile.tool(arm).slot for arm in arms},
                           status=('SAVED_TARGET_ADAPTER_READY' if family in ('reset', 'dual_transfer')
                                   else 'VISION_TARGET_VALIDATION_REQUIRED')))
    blocks.extend(dict(block_id=spec['block_id'], tool_profile=profile.revision,
                       status='OFFLINE_PREPARATION_ONLY')
                  for spec in manifest['offline_preparation'])
    return dict(tool_profile=profile.revision, blocks=blocks)


def runtime_catalog(site, resolve):
    from ares_r.ros_function_interface import build_catalog
    from contracts import runner_directory
    from scale_lower_center import profile_for
    from u14_contract import load_profile
    from dmp_v2 import load_profile as dmp_profile

    profile = load_site_tcp(site)
    directories = {}

    def check(spec):
        row = resolve(dict(block_id=spec['block_id'], expected_profile_revision=spec['expected_profile_revision'],
                           target_id_or_slot_id=str(spec['target_id_or_slot_id']), request_id='static-catalog',
                           onsite_observer_confirmed=True, prepared_environment_confirmed=True,
                           payload_session_id=''))
        family = row['family']
        if family not in ('dual_transfer','v16'):
            key = family, row['slot'] == 2
            if key not in directories:
                directories[key] = runner_directory(site, row)
        if family == 'scale_v3':
            profile_for(site, row)
        elif family == 'u0':
            load_profile(site,row['ros_code'])
        elif family == 'dmp_v2':
            dmp_profile(site, row)

    result = build_catalog(site, resolve, check)
    for row in result['functions']:
        row['tcp_profile'] = profile.revision
        if row['status'] != 'OFFLINE_PREPARATION':
            row['tool_slots'] = {'right': profile.right.slot}
            if row['block_id'] in ('RAWU0-08', 'RAWU0-09'):
                row['tool_slots']['left'] = profile.left.slot
    return result
