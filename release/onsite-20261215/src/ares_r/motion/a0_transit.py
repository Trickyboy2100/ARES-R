"""A0 V3.3 long moves. Only used inside the canonical owned manual-pose job."""
import hashlib
import json
import math
import numpy as np
from scipy.spatial.transform import Rotation
from pathlib import Path

from .cartesian_speed import CartesianSpeed, TRANSIT as PROFILE
from .jaka_session import JakaMotionSession
from .tcp_profile import load_site_tcp, xyz_rpy_matrix

PAIR = 'to_center_preplace'
SAVED = {'to_center': 'right/center', PAIR: 'right/center', 'empty_return': 'right/lower_center',
         'align_lower': 'right/lower_center'}
CONTACT = {'descend': 30, 'retreat': 40, 'align_lower': 40}


def speed_for(stage):
    if stage in CONTACT:
        return CartesianSpeed(PROFILE.revision, CONTACT[stage], 100, .2, .2, PROFILE.speed_envelope_id)
    if stage not in ('to_center', PAIR, 'empty_return', 'preplace'):
        raise ValueError('A0_UNKNOWN_TRANSIT')
    return PROFILE


def difference(a, b):
    a,b = np.asarray(a), np.asarray(b)
    if not all(t.shape == (4,4) and np.isfinite(t).all() for t in (a,b)):
        raise ValueError('A0_NONFINITE_START_POSE')
    return (float(np.linalg.norm(a[:3,3]-b[:3,3])*1000),
            math.degrees(Rotation.from_matrix(a[:3,:3].T@b[:3,:3]).magnitude()))


def check_entry(target, actual):
    mm,deg = difference(target, actual)
    if mm > 50+1e-8 or deg > 3+1e-8:
        raise RuntimeError(f'A0_LOWER_CENTER_OUT_OF_RANGE: {mm:.3f}mm {deg:.3f}deg')
    return dict(distance_mm=mm,angle_deg=deg,align=(mm>3 or deg>.5))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_job(root, run, stage):
    job = json.loads((root/'worklog/runtime/demo-console/job.json').read_text())
    if not (job.get('state') == 'RUNNING' and job.get('strategy') == 'ros_slot_supervised'
            and (job.get('demo_id') == 'RA0P0' or
                 (job.get('demo_id') == 'RA0F0' and stage == 'align_lower'))
            and job.get('run_id') == run
            and stage in (*SAVED, 'preplace', 'descend', 'retreat') and len(run) == 32
            and all(c in '0123456789abcdef' for c in run)):
        raise RuntimeError('A0_TRANSIT_OWNER_CHANGED')


def require_at(target, actual, name):
    mm, angle = difference(target, actual)
    if mm > 3 or angle > .5:
        raise RuntimeError(f'A0_{name}_UNVERIFIED: {mm:.3f}mm {angle:.3f}deg')


def preplace_target(folder):
    from .stage_motion import rigid
    observation = json.loads((folder/'detection.json').read_text())
    if (observation.get('scan_pose') != 'right/lower_center'
            or observation.get('epic_command') != '320,2,9,1,1,0' or observation.get('error')):
        raise ValueError('A0_ID9_LOWER_SCAN_REQUIRED')
    above = rigid(json.loads((folder/'target.json').read_text())['corrected_body']).copy()
    above[2,3] += .060
    return above


def prepare(root, body, actual, path, output, provider, text):
    stage, run = body['a0_transit'], body['a0_run_id']
    validate_job(root, run, stage)
    profile = speed_for(stage)
    if (body.get('slot_ros_owner') is not True or not body.get('demo_console_token')
            or body['arm'] != 'right' or body['control_mode'] != 'JAKA_MOVEL'
            or (body['frame'],body['translation_unit'],body['rotation_unit']) != ('BODY','m','rad')
            or any(k in body for k in ('jog','joint_preset','sequence_body_poses','saved_pose_speed_profile'))
            or body['linear_speed_mm_s'] != profile.linear_speed_mm_s):
        raise ValueError('A0_TRANSIT_REQUEST_INVALID')
    tool = load_site_tcp(root).right
    tool.require(dict(actual, controller_ip=tool.controller_ip))
    binding = body.get('saved_pose_binding')
    if (binding or {}).get('pose_id') != SAVED.get(stage):
        raise ValueError('A0_TRANSIT_BINDING_MISMATCH')
    extra = []
    if stage in ('preplace','descend','retreat'):
        file = root/'worklog/evidence/demo-console'/run/'native-run/target.json'
        above = np.array(json.loads(file.read_text())['corrected_body'], dtype=float)
        if stage == 'preplace':
            above[2,3] += .060
        if stage == 'retreat':
            released = file.with_name('release-readback.json')
            opening = json.loads(released.read_text())['actual_raw']
            if not (380 <= opening <= 420):
                raise RuntimeError('A0_RETREAT_RELEASE_UNCONFIRMED')
            extra.append(released)
            mm,deg = difference(above, actual['T_body_tcp'])
            if mm > 3 or deg > .5:
                raise RuntimeError(f'A0_RETREAT_START_CHANGED: {mm:.3f}mm {deg:.3f}deg')
            above[0,3] -= .040
        if not (np.allclose(above[:3,3], body['pose'][:3], atol=1e-8, rtol=0)
                and np.allclose(above[:3,:3], Rotation.from_euler('xyz', body['pose'][3:]).as_matrix(), atol=1e-8, rtol=0)):
            raise ValueError('A0_PLACE_TARGET_CHANGED: '+stage)
    else:
        saved = root/'worklog/evidence/demo-console'/run/'native-run/saved-poses.json'
        pose = json.loads(saved.read_text())['poses'][SAVED[stage]]
        if (pose['target_body_m_rad'] != body['pose'] or pose['revision'] != binding['revision']
                or pose['source_sha256'] != binding['source_sha256']):
            raise ValueError('A0_SAVED_TARGET_CHANGED')
        file = saved
        if stage == PAIR:
            lower = json.loads(saved.read_text())['poses']['right/lower_center']
            require_at(xyz_rpy_matrix(lower['target_body_m_rad']), actual['T_body_tcp'],'LOWER_CENTER')
            preplace_target(saved.parent)
            extra.extend([saved.with_name('target.json'), saved.with_name('detection.json'),
                          root/'src/ares_r/motion/stage_motion.py',root/'config/jaka_mini2_motion.site.json',
                          root/'config/system.json'])
        if stage == 'align_lower':
            check_entry(xyz_rpy_matrix(body['pose']),actual['T_body_tcp'])
    files = {str(f): digest(f) for f in (file, *extra, Path(__file__), root/'scripts/run_manual_pose.py',
             root/'native/jaka_motion_session',root/'src/ares_r/motion/jaka_session.py',
             root/'src/ares_r/motion/cartesian_speed.py',root/'config/motion_speed_envelopes.json',
             root/'config/jaka_tcp.site.json',root/'config/robot_world.json')}
    def write(q):
        path.write_text(text(q) + f'{profile.orientation_speed_rad_s} {profile.orientation_acceleration_rad_s2}\n')
    write([0]*6)
    with session(root, output, provider, False) as robot:
        reply = robot.request('PREPARE', path, timeout=20)
        if reply.get('event') != 'prepared' or reply.get('motion_sent') is not False:
            raise RuntimeError('A0_TRANSIT_BAD_PREPARE_RECEIPT')
        goal = reply['goal_joints_rad']
    write(goal)
    files[str(path)] = digest(path)
    return goal, files


def session(root, output, provider, execute):
    return JakaMotionSession(root, 'right', owner_token=output.parent.name, stop_file=provider.stop,
                             output=output/'session', allow_execute=execute,
                             speed_envelope_id=PROFILE.speed_envelope_id)


def execute(root, manifest, output, provider):
    info = manifest['a0_transit']
    validate_job(root, info['run_id'], info['stage'])
    if (manifest['arm']!='right' or manifest['control_mode']!='JAKA_MOVEL'
            or info['revision']!=PROFILE.revision):
        raise RuntimeError('A0_TRANSIT_MANIFEST_CHANGED')
    if provider.stop.exists():
        raise RuntimeError('STOP_REQUESTED')
    with session(root, output, provider, True) as robot:
        provider.children=[robot.process]
        validate_job(root, info['run_id'], info['stage'])
        if info['stage'] in ('align_lower', 'retreat'):
            state=robot.snapshot('right')
            load_site_tcp(root).right.require(state)
            if state.get('controller_health_passed') is not True or state.get('in_position') is not True:
                raise RuntimeError('A0_START_NOT_SETTLED')
            mount=json.loads((root/'config/robot_world.json').read_text())['arms']['right']
            pose=xyz_rpy_matrix(mount['base_xyz_m']+mount['base_rpy_rad'])@xyz_rpy_matrix(state['tcp_mm_rad'],mm=True)
            target=xyz_rpy_matrix(manifest['target_body_m_rad'])
            if info['stage']=='align_lower':
                check_entry(target,pose)
            else:
                target[0,3]+=.040
                mm,deg=difference(target,pose)
                if mm>3 or deg>.5:
                    raise RuntimeError(f'A0_RETREAT_START_CHANGED: {mm:.3f}mm {deg:.3f}deg')
        path=manifest['native_input']
        provider.invalidate_scene('MANUAL_JAKA_START')
        with (output/'native.jsonl').open('x') as stream:
            reply=robot.request('EXECUTE',path,timeout=185,stream=stream)
        if reply.get('event') != 'arrival' or reply.get('ok') is not True:
            raise RuntimeError('A0_TRANSIT_ARRIVAL_UNCONFIRMED')
        if info['stage'] == PAIR:
            follow_preplace(root, manifest, output, provider, robot, reply)


def follow_preplace(root, manifest, output, provider, robot, arrival):
    """Keep the original job, servo lock and stop channel through both MoveLs."""
    from .stage_motion import MotionSegment, MotionBackend, StageMotion, JakaMoveLDriver
    run = manifest['a0_transit']['run_id']
    folder = root/'worklog/evidence/demo-console'/run/'native-run'
    def guard():
        if provider.stop.exists():
            raise RuntimeError('STOP_REQUESTED')
        validate_job(root, run, PAIR)
    guard()
    state = robot.snapshot('right')
    tool = load_site_tcp(root).right
    tool.require(state)
    if state.get('controller_health_passed') is not True or state.get('in_position') is not True:
        raise RuntimeError('A0_CENTER_NOT_SETTLED')
    require_at(xyz_rpy_matrix(manifest['target_arm_base_mm_rad'],mm=True),
               xyz_rpy_matrix(state['tcp_mm_rad'],mm=True),'CENTER')
    tmp = output/'center-confirmed.tmp'
    tmp.write_text(json.dumps(dict(arrival=arrival, snapshot=state,run_id=run)))
    tmp.replace(output/'center-confirmed.json')
    for path,sha in manifest['files'].items():
        if digest(path)!=sha:
            raise RuntimeError('A0_FOLLOW_BINDING_CHANGED: '+path)
    epoch = root/'worklog/runtime/manual-control-epoch'
    if manifest['control_epoch'] != (epoch.read_text() if epoch.exists() else ''):
        raise RuntimeError('POWER_CHANGED_REPREPARE')
    segment = MotionSegment(stage='preplace',arm='right',target_body=preplace_target(folder),
        backend=MotionBackend.JAKA_MOVEL,linear_speed_mm_s=PROFILE.linear_speed_mm_s,
        linear_acceleration_mm_s2=PROFILE.linear_acceleration_mm_s2,
        orientation_speed_rad_s=PROFILE.orientation_speed_rad_s,
        orientation_acceleration_rad_s2=PROFILE.orientation_acceleration_rad_s2,
        speed_envelope_id=PROFILE.speed_envelope_id)
    driver = JakaMoveLDriver(root, snapshot=robot.snapshot, guard=guard, invalidate=provider.invalidate_scene,
                            stop_file=provider.stop,owner_token=output.parent.name,session=robot)
    motion = StageMotion({'JAKA_MOVEL':driver})
    plan = motion.prepare(segment,output/'preplace-prepare')
    binding = plan['manifest']
    tool.require(binding)
    guard()
    proof = motion.execute(segment,plan,output/'preplace-execute')
    require_at(segment.target_body,proof['actual_body'],'PREPLACE')
    records = [json.loads(line) for line in Path(proof['native_log']).read_text().splitlines() if line.startswith('{')]
    dispatch = [row['monotonic_s'] for row in records if row.get('event')=='dispatch']
    if (len(dispatch)!=1 or not records or records[-1].get('event')!='arrival'
            or records[-1].get('ok') is not True or dispatch[0]<arrival['monotonic_s']):
        raise RuntimeError('A0_PREPLACE_RECEIPT_INVALID')
    timing = dict(center_arrival_s=arrival['monotonic_s'], preplace_dispatch_s=dispatch[0],
                  gap_s=dispatch[0]-arrival['monotonic_s'])
    (output/'lift-preplace-timing.json').write_text(json.dumps(timing))
