"""Water/fineness station R11 adapter for the pinned DMP motion runner."""

import json
import math
import os
from pathlib import Path
import time
import importlib.util
from ares_r.motion.tcp_profile import load_site_tcp, rebind_saved_record

from scale_lower_center import emit


PROFILE_FILE = Path('config/dmp_v2.1.site.json')


def load_profile(site, row):
    path = Path(site)/PROFILE_FILE
    if not path.is_file():
        raise RuntimeError('DMP_V2_SITE_PROFILE_REQUIRED')
    profile = json.loads(path.read_text()).get('blocks', {}).get(row['ros_code'], {})
    if row['ros_code']=='RD1P0' and profile.get('supervised_trial'):
        from d1_place import trial_profile
        return trial_profile(site,row)
    if row['ros_code']=='RD1F0' and profile.get('supervised_trial'):
        from d1_trial import trial_profile
        return trial_profile(site,row)
    if (profile.get('commissioned') is not True or profile.get('revision') != row['revision']
            or not profile.get('physical_evidence') or not profile.get('lower_center_revision')):
        raise RuntimeError('DMP_V2_PHYSICAL_COMMISSIONING_REQUIRED')
    for key, length in (('target_min_body_m', 3), ('target_max_body_m', 3),
                        ('offset_detection_m_rad', 6)):
        value = profile.get(key)
        if (not isinstance(value, list) or len(value) != length
                or not all(type(v) in (int, float) and math.isfinite(v) for v in value)):
            raise ValueError('DMP_V2_INVALID_PROFILE_FIELD: '+key)
    if not all(lo < hi for lo, hi in zip(profile['target_min_body_m'], profile['target_max_body_m'])):
        raise ValueError('DMP_V2_INVALID_BODY_WORKSPACE')
    if row['route']=='STANDARD' and (not profile.get('offset_revision') or not profile.get('offset_evidence')
                                     or profile.get('offset_epic_id')!=row['epic_id']):
        raise ValueError('DMP_V2_SIEVE_OFFSET_NOT_REGISTERED')
    return profile


def expected_command(row):
    return f"320,2,{row['epic_id']},1,1,0"


def route_profile(row, profile):
    """DETECTION coordinates, shared left berth anchor for both right actions."""
    return dict(slot='dmp_sieve_right' if row['route']=='STANDARD' else 'dmp_tray_left',
                offset_frame='DETECTION', offset_m_rad=profile['offset_detection_m_rad'],
                offset_revision=profile.get('offset_revision'), reference_command=expected_command(row))


def bind_epic(config, row, profile, client_type):
    command = expected_command(row)
    name = 'right_dmp_v2_'+row['ros_code'].lower()
    template = dict(config['task_profiles']['right_pick'])
    template.update(space_id=2, object_id=row['epic_id'], camera_id=1, command=command,
                    purpose='pick' if row['action']=='F' else 'place', state='UNCOMMISSIONED')
    local = dict(config, task_profiles={**config['task_profiles'], name: template})
    return client_type(local, command), route_profile(row, profile), name


def load_source(directory, row):
    from id11_profile import DmpEpicClient
    spec = importlib.util.spec_from_file_location('dmp_worker', directory/'dmp_actions.py')
    source = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source)
    source.ROUTE = row['route']
    source.TOOL = load_site_tcp(source.ROOT).right
    return source, DmpEpicClient


def lower_target(source, profile):
    import numpy as np
    saved = source.load('config/manual_saved_poses.json')['poses']['right/lower_center']
    if str(saved['revision']) != str(profile['lower_center_revision']):
        raise RuntimeError('DMP_V2_LOWER_CENTER_REVISION_CHANGED')
    return np.asarray(rebind_saved_record(saved, source.TOOL)['T_body_tcp'])


def check_lower(source, profile):
    import numpy as np
    from scipy.spatial.transform import Rotation

    state = source.wait_stable()
    source.TOOL.require(state)
    if state.get('controller_health_passed') is not True or state.get('in_position') is not True:
        raise RuntimeError('DMP_V2_RIGHT_TOOL_OR_STATE_MISMATCH')
    target = lower_target(source, profile)
    mount = source.load('config/robot_world.json')['arms']['right']
    tcp = state['tcp_mm_rad']
    actual = source.transform_xyz_rpy(mount['base_xyz_m'], mount['base_rpy_rad']) @ source.transform_xyz_rpy(
        np.asarray(tcp[:3])*.001, tcp[3:])
    millimetres = float(np.linalg.norm(actual[:3,3]-target[:3,3])*1000)
    degrees = math.degrees(Rotation.from_matrix(target[:3,:3].T@actual[:3,:3]).magnitude())
    if not all(math.isfinite(v) for v in (millimetres, degrees)) or millimetres > 3 or degrees > .5:
        raise RuntimeError(f'DMP_V2_LOWER_CENTER_REQUIRED: {millimetres:.2f} mm / {degrees:.2f} deg')
    return dict(position_error_mm=millimetres, orientation_error_deg=degrees, actual=state)


def read_gripper(source, holding):
    readings = []
    for index in range(3):
        if index:
            time.sleep(.2)
        record = source.rpc('manual_gripper', dict(arm='right', operation='read'))
        if record.get('state') != 'SUCCEEDED':
            raise RuntimeError('DMP_V2_GRIPPER_READBACK_FAILED')
        readings.append(float(record['actual_raw']))
    if not all(math.isfinite(value) for value in readings) or max(readings)-min(readings) > 20:
        raise RuntimeError('DMP_V2_GRIPPER_NOT_STABLE')
    if holding and not all(20 < value < 380 for value in readings):
        raise RuntimeError('DMP_V2_GRASP_NOT_CONFIRMED')
    if not holding and not all(abs(value-400) <= 20 for value in readings):
        raise RuntimeError('DMP_V2_RELEASE_NOT_CONFIRMED')
    return readings


def release_evidence(source, out):
    """Keep a confirmed release visible even when retreat or final arrival fails."""
    from milestones import read_json
    import re
    plan_id = read_json(out/'place-release-retreat-sequence-plan.json').get('plan_id', '')
    if not isinstance(plan_id, str) or not re.fullmatch('[0-9a-f]{32}', plan_id):
        return ''
    execute = source.ROOT/'worklog/evidence/manual-pose'/plan_id/'execute'
    for path in sorted(execute.glob('gripper-before-*.json')):
        proof = read_json(path)
        if proof.get('motion_sent') is True and proof.get('state')=='PASS' and proof.get('target_raw')==400:
            return str(path)
    return ''


def run(source, client_type, args, row, profile, out):
    trial=row['ros_code']=='RD1F0' and bool(profile.get('supervised_trial'))
    if trial:
        import d1_trial
        d1_trial.guard(source,row,profile,out)
        d1_trial.bind(source,row,profile,out)
    placing=row['ros_code']=='RD1P0' and bool(profile.get('supervised_trial'))
    if placing:
        import d1_place
        d1_place.guard(source,row,profile,out)
        d1_place.bind(source,row,profile,out)
    source.bind = lambda config, action: bind_epic(config, row, profile, client_type)
    source.PROFILE = dict(function=row['native_code'], place_function=row['native_code'],
                          slot=route_profile(row, profile)['slot'],
                          revision=row['revision'], place_revision=row['revision'])
    original_scan = source.scan_slot
    original_check = source.move_lower_center
    original_target = source.lower_center_target

    def guarded_scan(number, directory, *, action='F'):
        if action != row['action']:
            raise RuntimeError('DMP_V2_ACTION_SCOPE_CHANGED')
        result = original_scan(number, directory, action=action)
        if trial:
            d1_trial.check_scan(source,row,profile,out,result)
            return result
        if placing:
            d1_place.check_scan(source,row,profile,out,result)
            return result
        if not all(lo <= x <= hi for lo, x, hi in zip(
                profile['target_min_body_m'], result[3][:3,3], profile['target_max_body_m'])):
            raise RuntimeError('DMP_V2_TARGET_OUTSIDE_COMMISSIONED_WORKSPACE')
        return result

    def stationary_entry(_output, phase):
        if phase != 'start':
            raise RuntimeError('DMP_V2_UNEXPECTED_SAVED_MOVE')
        return check_lower(source, profile)

    def bound_lower_target():
        return lower_target(source, profile)

    source.scan_slot = guarded_scan
    source.move_lower_center = stationary_entry
    source.lower_center_target = bound_lower_target
    stage = 'DMP_CHECK_LOWER_CENTER'
    started = time.monotonic()
    holding = row['action']=='F'
    artifact = out/'result.json'
    try:
        emit(stage, 'START')
        if holding:
            check_lower(source, profile)
        else:
            # run_place verifies lower_center immediately before its fresh scan.
            read_gripper(source, holding=True)
        emit(stage, 'PASS', phase_elapsed_s=time.monotonic()-started)
        stage = 'DMP_NATIVE_FLOW'
        (source.run_fetch if holding else source.run_place)(args)
        result = json.loads(artifact.read_text())
        if result.get('state') != row['terminal_state'] or result.get('function') != row['native_code']:
            raise RuntimeError('DMP_V2_NATIVE_TERMINAL_PROOF_MISSING')
        stage = 'DMP_VERIFY_FINAL_LOWER_CENTER'
        arrival = check_lower(source, profile)
        readings = read_gripper(source, holding)
        if trial:
            if not (out/'d1-grasp-confirmed.json').is_file():
                raise RuntimeError('DMP_V2_CLOSURE_PROOF_REQUIRED')
            result.update(runner_build=d1_trial.BUILD,grip_hold_verified=True)
        if placing:
            if not (out/'d1-release-confirmed.json').is_file():
                raise RuntimeError('DMP_V2_RELEASE_EVIDENCE_MISSING')
            result.update(runner_build=d1_place.BUILD,release_verified=True)
        if not holding and not release_evidence(source, out):
            raise RuntimeError('DMP_V2_RELEASE_EVIDENCE_MISSING')
        payload = 'HELD_CONFIRMED' if holding else 'RELEASED_CONFIRMED'
        result.update(success=True, terminal_pose='right/lower_center', payload_state=payload,
                      final_arrival=arrival, gripper_raw_readings=readings, elapsed_s=time.monotonic()-started)
        artifact.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        emit('LOWER_CENTER_CONFIRMED', 'CONFIRMED', payload)
    except Exception as error:
        out.mkdir(parents=True, exist_ok=True)
        result = json.loads(artifact.read_text()) if artifact.is_file() else {}
        primary = result.get('error') or str(error)
        released = release_evidence(source, out) if not holding else ''
        result.update(success=False, state='FAILED', stage=result.get('stage') or stage,
                      function=row['native_code'], error=primary,
                      payload_state='RELEASED_CONFIRMED' if released else 'UNKNOWN', release_evidence=released)
        artifact.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        raise
    finally:
        source.scan_slot, source.move_lower_center, source.lower_center_target = original_scan, original_check, original_target
