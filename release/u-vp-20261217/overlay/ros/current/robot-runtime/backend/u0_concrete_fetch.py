"""U0 oblique concrete pick. Target comes from a fresh Epic ID12 detection."""
import json
import math
from pathlib import Path
import time

REVISION = 'U0_CONCRETE_FETCH_V1_1'
TERMINAL = 'U0_FETCH_COMPLETED'
CONFIG = Path('config/u0_concrete_fetch_v1_1.site.json')
POSITION_TOLERANCE_M = .003
ORIENTATION_TOLERANCE_DEG = .5
GRIPPER_OPEN_RAW = 900
PREGRASP_LOCAL_Z_M = .055
ADVANCE_SPEED_MM_S = 100
LIFT_BODY_Z_M = .005
CENTER_ROLL_TOLERANCE_DEG = .5

# BODY horizontal is zero. Keep the detected pose intact, including roll.
APPROACH_NOMINAL_DOWN_DEG = 45.0
APPROACH_DOWN_TOLERANCE_DEG = 20.0
APPROACH_MAX_AZIMUTH_DEG = 45.0
_ANGLE_EPS_DEG = 1e-9


def load_profile(site):
    path = site / CONFIG
    if not path.is_file():
        raise ValueError(f'U0_PROFILE_REQUIRED: {CONFIG}')
    return validate_profile(json.loads(path.read_text()))


def validate_profile(profile):
    if profile.get('enabled') is not True:
        raise ValueError('U0_TARGET_NOT_COMMISSIONED')
    for field, expected in (('revision', REVISION), ('epic_command', '320,2,12,1,1,0')):
        if profile.get(field) != expected:
            raise ValueError(f'U0_TARGET_PROFILE_INVALID: {CONFIG}:{field} expected={expected}')
    return profile


def detect_target(profile, source, base, out):
    epic = source.load('config/system.json')['epic']
    epic['task_profiles']['right_pick'] = dict(epic['task_profiles']['right_pick'],
                                               object_id=12, command=profile['epic_command'])
    epic['detection_max_attempts'] = 3
    client = source.EpicClient(epic)
    try:
        detection = source.detection_dict(client._detect_profile('right_pick','pick:u0_concrete_id12'))
    finally:
        client.close()
    (out/'id12-detection.json').write_text(json.dumps(detection,indent=2,ensure_ascii=False))
    if not detection.get('success'):
        raise RuntimeError('U0_ID12_DETECTION_FAILED: '+str(detection.get('error')))
    pose = detection['pose']['values']
    if len(pose)!=6 or any(not math.isfinite(value) for value in pose):
        raise ValueError('U0_ID12_INVALID_POSE')
    return base@source.transform_xyz_rpy(pose[:3],pose[3:])


def approach_angles(grasp):
    x, y, z = grasp[:3, 2]
    return (math.degrees(math.atan2(-z, math.hypot(x, y))),
            math.degrees(math.atan2(y, x)))


def grasp_targets(profile, target):
    import numpy as np

    grasp = np.asarray(target, dtype=float)
    if (grasp.shape != (4, 4) or not np.isfinite(grasp).all()
            or not np.allclose(grasp[3], [0, 0, 0, 1])
            or not np.allclose(grasp[:3, :3].T @ grasp[:3, :3], np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(grasp[:3, :3]), 1, atol=1e-6)):
        raise ValueError('U0_ID12_INVALID_POSE')
    depression, azimuth = approach_angles(grasp)
    if (abs(depression - APPROACH_NOMINAL_DOWN_DEG) > APPROACH_DOWN_TOLERANCE_DEG + _ANGLE_EPS_DEG
            or abs(azimuth) > APPROACH_MAX_AZIMUTH_DEG + _ANGLE_EPS_DEG):
        raise ValueError(f'U0_ID12_APPROACH_NOT_OBLIQUE_FORWARD: {depression:.3f} deg down, '
                         f'{azimuth:.3f} deg azimuth; expected down '
                         f'{APPROACH_NOMINAL_DOWN_DEG:g} +/- {APPROACH_DOWN_TOLERANCE_DEG:g}, '
                         f'azimuth +/- {APPROACH_MAX_AZIMUTH_DEG:g} deg')
    pregrasp = grasp.copy()
    pregrasp[:3, 3] -= PREGRASP_LOCAL_Z_M * grasp[:3, 2]
    return pregrasp, grasp


def roll_error_deg(matrix, reference):
    """Twist relative to the grasp, around the jaw's forward (local +Z) axis."""
    from scipy.spatial.transform import Rotation

    relative = Rotation.from_matrix(reference.T @ matrix[:3,:3]).as_quat()
    axial, scalar = relative[2], relative[3]
    if math.hypot(axial, scalar) < math.sin(math.radians(2.5)):
        raise ValueError('U0_TCP_ROLL_NEAR_SINGULAR')
    angle = 2 * math.atan2(axial, scalar)
    return abs(math.degrees(math.atan2(math.sin(angle), math.cos(angle))))


def validate_roll_path(rows, fk, reference):
    import numpy as np

    points = np.asarray(rows, dtype=float)
    if points.ndim != 2 or points.shape[1] != 6 or len(points) < 2 or not np.isfinite(points).all():
        raise ValueError('U0_CENTER_NATIVE_ROWS_INVALID')
    maximum = roll_error_deg(fk(points[0]), reference)
    count = 1
    for start, end in zip(points[:-1], points[1:]):
        steps = max(2, math.ceil(float(np.max(np.abs(end-start))) / .005))
        for i in range(1, steps + 1):
            actual = fk(start + (end-start) * (i / steps))
            maximum = max(maximum, roll_error_deg(actual, reference))
            count += 1
    return maximum, count


def center_goal(center, reference):
    """Use the saved center XYZ and approach direction, with zero jaw twist."""
    import numpy as np
    from scipy.spatial.transform import Rotation

    pose = center['target_body_m_rad']
    center_axis = Rotation.from_euler('xyz', pose[3:]).as_matrix()[:,2]
    local_axis = reference.T @ center_axis
    cross = np.cross([0.,0.,1.], local_axis)
    sine = float(np.linalg.norm(cross))
    angle = math.atan2(sine, float(local_axis[2]))
    if angle >= math.radians(175):
        raise ValueError('U0_TCP_ROLL_NEAR_SINGULAR')
    swing = Rotation.from_rotvec(cross * (angle / sine) if sine > 1e-10 else cross)
    target = np.eye(4)
    target[:3,:3] = reference @ swing.as_matrix()
    target[:3,3] = pose[:3]
    return target


def emit(stage,state,**details):
    print(json.dumps(dict(progress='START' if state=='START' else 'END',
                          stage=stage,state=state,**details)),flush=True)


def verify_prepared_transfer(prepare, hold_roll=None):
    """Bind the actual packaged joint endpoint to the original six-axis goal."""
    import numpy as np
    from scipy.spatial.transform import Rotation
    from ares_r.motion.runtime_goal_ik import RuntimeGoalIK

    manifest=json.loads((prepare/'prepared.json').read_text())['manifest']
    request=json.loads((prepare/'phase_1/right-planning/planner_request.json').read_text())
    model=RuntimeGoalIK(request['robot_yaml_urdf'],request['T_body_model'],request['T_link6_tcp'])
    points = manifest['context']['rows']['right']
    actual = model.fk(points[-1])
    target=manifest['target_body_m_rad']
    translation=float(np.linalg.norm(actual[:3,3]-target[:3]))
    rotation=float(math.degrees(Rotation.from_matrix(
        Rotation.from_euler('xyz',target[3:]).as_matrix().T@actual[:3,:3]).magnitude()))
    passed=(math.isfinite(translation) and math.isfinite(rotation)
            and translation<=POSITION_TOLERANCE_M and rotation<=ORIENTATION_TOLERANCE_DEG)
    (prepare/'u0-terminal-tcp-verification.json').write_text(json.dumps(dict(
        passed=passed,position_error_mm=translation*1000,orientation_error_deg=rotation),indent=2))
    if hold_roll is not None:
        reference = Rotation.from_quat(hold_roll).as_matrix()
        maximum, count = validate_roll_path(points, model.fk, reference)
        (prepare/'u0-center-roll-verification.json').write_text(json.dumps(dict(
            passed=maximum<=CENTER_ROLL_TOLERANCE_DEG, grasp_orientation_quat_xyzw=hold_roll,
            max_roll_error_deg=maximum, samples=count),indent=2))
        if maximum > CENTER_ROLL_TOLERANCE_DEG:
            raise RuntimeError(f'U0_CENTER_ROLL_PATH_REJECTED: {maximum:.3f} deg')
    if not passed:
        raise RuntimeError(
            f'U0_PREGRASP_IK_TARGET_MISMATCH: {translation*1000:.2f} mm / {rotation:.3f} deg')


def verify_gripper_command(provider, target, output, *, verify_only=False):
    from ares_r.adapters.serial_gripper import SerialGripper

    device=SerialGripper('right',provider.config['grippers']['right'])
    cfg=json.loads((Path(provider.root)/'config/tray_to_groove_v2.json').read_text())['grasp_verification']
    record=dict(target_raw=target,state='START',motion_sent=False,reads=[],verify_only=verify_only)

    def save():
        output.write_text(json.dumps(record,indent=2))

    def guard():
        if provider.stop.exists():
            raise RuntimeError('STOP_REQUESTED')

    try:
        guard()
        if not verify_only:
            provider.invalidate_scene('U0_GRIPPER_CHANGED')
            guard()
            record['motion_sent']='UNKNOWN'
            save()
            device.move_to(target)
            record['motion_sent']=True
        start=time.monotonic()
        while time.monotonic()-start<2.5:
            guard()
            if time.monotonic()-start>=.5:
                try:
                    value=float(device.position())
                except RuntimeError as error:
                    if (str(error) != 'right gripper response length 0, expected 8'
                            or 'read_retry' in record):
                        raise
                    record['read_retry'] = str(error)
                    record['window_start'] = len(record['reads'])
                    save()
                    time.sleep(.1)
                    continue
                if not math.isfinite(value):
                    raise RuntimeError('U0_GRIPPER_NONFINITE_READBACK')
                if not 0 <= value <= 1000:
                    raise RuntimeError(f'U0_GRIPPER_INVALID_READBACK: {value}')
                record['reads'].append(value)
                window=record['reads'][record.get('window_start',0):][-4:]
                if target==GRIPPER_OPEN_RAW and abs(value-target)<=20:
                    break
                if target==0 and len(window)==4 and max(window)-min(window)<=cfg['maximum_readback_spread_raw']:
                    if max(window)<=cfg['minimum_hold_above_closed_raw']:
                        raise RuntimeError('U0_GRIPPER_CLOSED_EMPTY: '+str(window))
                    if min(window)<=cfg['minimum_hold_above_closed_raw'] or max(window)>=GRIPPER_OPEN_RAW-20:
                        raise RuntimeError('GRASP_NOT_CONFIRMED: '+str(window))
                    break
            time.sleep(.1)
        else:
            raise RuntimeError('U0_GRIPPER_SETTLE_TIMEOUT')
        record['state']='PASS'
    except Exception as error:
        record.update(state='FAILED',error=str(error))
        raise
    finally:
        save()


def execute_fetch(profile, out, source):
    import numpy as np
    from scipy.spatial.transform import Rotation

    def stage(name, operation):
        started = time.monotonic()
        emit(name,'START')
        try:
            result=operation()
        except Exception as error:
            emit(name,'FAILED',phase_elapsed_s=time.monotonic()-started)
            (out/'result.json').write_text(json.dumps(dict(
                success=False,function='AU0F0',stage=name,error=str(error)),ensure_ascii=False))
            raise
        emit(name,'PASS',phase_elapsed_s=time.monotonic()-started)
        return result

    from ares_r.motion.tcp_profile import load_site_tcp
    from tcp_transition import reset_target, move_from_checked_pose
    calibration = load_site_tcp(source.ROOT)
    validate_profile(profile)
    mount=source.load('config/robot_world.json')['arms']['right']
    base=source.transform_xyz_rpy(mount['base_xyz_m'],mount['base_rpy_rad'])

    def actual_pose():
        s=source.wait_stable()
        calibration.right.require(s)
        if s.get('in_position') is not True or s.get('controller_health_passed') is not True:
            raise RuntimeError('U0_RIGHT_TOOL_OR_STATE_MISMATCH')
        tcp=s['tcp_mm_rad']
        return base@source.transform_xyz_rpy(np.asarray(tcp[:3])*.001,tcp[3:])

    out.mkdir(parents=True,exist_ok=True)
    def read_center():
        return reset_target(source.ROOT, 'right/center', profile=calibration)

    stage('U0_CHECK_START',actual_pose)
    center, calibrated_pose = stage('U0_BIND_CENTER',read_center)
    pregrasp,grasp=stage('U0_SCAN_ID12',lambda:grasp_targets(
        profile,detect_target(profile,source,base,out)))
    down, azimuth = approach_angles(grasp)
    (out/'grasp-targets.json').write_text(json.dumps(dict(
        approach_down_deg=down, approach_azimuth_deg=azimuth,
        approach_nominal_down_deg=APPROACH_NOMINAL_DOWN_DEG,
        approach_down_tolerance_deg=APPROACH_DOWN_TOLERANCE_DEG,
        approach_max_azimuth_deg=APPROACH_MAX_AZIMUTH_DEG,
        pregrasp_body_tcp=pregrasp.tolist(),grasp_body_tcp=grasp.tolist(),
        pregrasp_offset_local_z_mm=-55),indent=2))
    def near(actual,desired,position_tol_m):
        return (np.linalg.norm(actual[:3,3]-desired[:3,3])<=position_tol_m and
                Rotation.from_matrix(desired[:3,:3].T@actual[:3,:3]).magnitude()
                <=math.radians(ORIENTATION_TOLERANCE_DEG))

    def to_pregrasp():
        if near(actual_pose(),pregrasp,.001):
            return
        move_from_checked_pose(source, pregrasp, 'CUROBO_SERVOJ')
        if not near(actual_pose(),pregrasp,POSITION_TOLERANCE_M):
            raise RuntimeError('U0_PREGRASP_TCP_ARRIVAL_UNVERIFIED')

    def gripper(raw):
        if source.rpc('slot_u0_gripper',dict(position_raw=raw)).get('state')!='PASS':
            raise RuntimeError('U0_GRIPPER_COMMAND_UNVERIFIED')

    stage('U0_OPEN_GRIPPER',lambda:gripper(GRIPPER_OPEN_RAW))
    stage('U0_FREE_TRANSFER_TO_PREGRASP',to_pregrasp)

    def advance():
        source.move(grasp,'JAKA_MOVEL',linear_speed_mm_s=ADVANCE_SPEED_MM_S)
        if not near(actual_pose(),grasp,POSITION_TOLERANCE_M):
            raise RuntimeError('U0_GRASP_TCP_ARRIVAL_UNVERIFIED')
    stage('U0_ADVANCE_LOCAL_Z',advance)
    stage('U0_CLOSE_GRIPPER',lambda:gripper(0))
    emit('U0_GRIPPER_CLOSE_VERIFIED','CONFIRMED')

    def lift():
        start=actual_pose()
        if not near(start,grasp,POSITION_TOLERANCE_M):
            raise RuntimeError('U0_GRASP_TCP_ARRIVAL_UNVERIFIED')
        target=start.copy()
        reference = start[:3,:3].copy()
        target[2,3] += LIFT_BODY_Z_M
        (out/'lift-target.json').write_text(json.dumps(dict(
            start_body_tcp=start.tolist(),target_body_tcp=target.tolist(),
            delta_body_m=[0,0,LIFT_BODY_Z_M]),indent=2))
        move_from_checked_pose(source, target, 'JAKA_MOVEL')
        after=actual_pose()
        if not near(after,target,.001) or roll_error_deg(after,reference)>CENTER_ROLL_TOLERANCE_DEG:
            raise RuntimeError('U0_LIFT_TCP_ARRIVAL_UNVERIFIED')
        return reference

    reference = stage('U0_LIFT_BODY_Z',lift)
    emit('U0_LIFT_5MM_CONFIRMED','CONFIRMED')
    emit('LIFT_CONFIRMED','CONFIRMED')

    def return_center():
        target = center_goal(dict(center, target_body_m_rad=calibrated_pose), reference)
        pose = [*target[:3,3], *Rotation.from_matrix(target[:3,:3]).as_euler('xyz')]
        body = dict(arm='right',frame='BODY',pose=pose,translation_unit='m',rotation_unit='rad',
                    control_mode='CUROBO_SERVOJ',base_monitor_mode='BODY_LOCAL_SLAM_DIAGNOSTIC',
                    native_velocity_rad_s=.12,native_acceleration_rad_s2=.10,
                    saved_pose_binding=center,u0_grasp_quat_xyzw=Rotation.from_matrix(reference).as_quat().tolist())
        plan = source.rpc('manual_pose_prepare',body)
        source.execute_prepared(plan)
        actual = actual_pose()
        if not near(actual,target,POSITION_TOLERANCE_M) or roll_error_deg(actual,reference)>CENTER_ROLL_TOLERANCE_DEG:
            raise RuntimeError('U0_CENTER_ARRIVAL_UNVERIFIED')

    stage('U0_RETURN_CENTER_HOLD_ROLL',return_center)

    def confirm_hold():
        result=source.rpc('slot_u0_gripper',dict(position_raw=0,verify_hold=True))
        if result.get('state')!='PASS':
            raise RuntimeError('U0_CENTER_HOLD_UNVERIFIED')

    stage('U0_VERIFY_CENTER_HOLD',confirm_hold)
    emit('U0_HOLD_CENTER_CONFIRMED','CONFIRMED')
    (out/'result.json').write_text(json.dumps(dict(success=True,function='AU0F0',state=TERMINAL,
        terminal_pose='right/center',lift_height_mm=5,grasp_orientation_quat_xyzw=Rotation.from_matrix(reference).as_quat().tolist(),
        center_revision=center['revision'],grip_hold_verified=True),indent=2))
