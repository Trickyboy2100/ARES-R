"""Fixed controller-coordinate zero targets for the saved-position interface."""

import hashlib
import math
from pathlib import Path


NAME = 'joint_zero'
MODE = 'CUROBO_SERVOJ'
JOINTS = (0.0,) * 6
SPEED = {'default':0.2,'min':0.001,'max':0.2}
ARRIVAL_TOLERANCE_RAD = math.radians(0.05)


def entry(root, arm):
    if arm not in ('right','left'):
        raise ValueError('ARM_REQUIRED')
    path = Path(__file__).resolve()
    return dict(pose_id=f'{arm}/{NAME}',arm=arm,name=NAME,
                label=('右臂' if arm=='right' else '左臂')+' 关节零位',
                available=True,target_kind='JOINTS',target_joints_rad=list(JOINTS),
                target_body_m_rad=None,control_mode=MODE,revision='JOINT_ZERO_V1',
                source=str(path.relative_to(Path(root).resolve())),
                source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                tool_id=None,provenance='FIXED_CONTROLLER_JOINT_TARGET',
                note='J1–J6 均为 0°。关节规划及到位回读通过后才计完成，待实机验证。')


def with_entries(root, catalog):
    return dict(catalog,poses=[*catalog['poses'],entry(root,'right'),entry(root,'left')],
                joint_zero_speed_rad_s=dict(SPEED))


def match(root, pose_id):
    arm, separator, name = str(pose_id).partition('/')
    if separator and name == NAME and arm in ('right','left'):
        return entry(root,arm)
    return None


def validate_request(root, body):
    if (body.get('joint_preset') != NAME or body.get('control_mode') != MODE
            or body.get('demo_console_token') or body.get('slot_ros_owner')
            or body.get('saved_pose_binding') != entry(root,body.get('arm'))):
        raise ValueError('SAVED_JOINT_ZERO_BINDING_REQUIRED')
    speed = float(body.get('native_velocity_rad_s',SPEED['default']))
    if not math.isfinite(speed) or not SPEED['min'] <= speed <= SPEED['max']:
        raise ValueError('SAVED_JOINT_ZERO_SPEED_OUT_OF_RANGE')
    return list(JOINTS)


def prepare(backend, row, body):
    if body.get('control_mode',MODE) != MODE:
        raise ValueError('SAVED_JOINT_ZERO_REQUIRES_CUROBO_SERVOJ')
    request = dict(joint_preset=NAME,arm=row['arm'],control_mode=MODE,saved_pose_binding=row,
                   native_velocity_rad_s=body.get('joint_speed_rad_s',SPEED['default']),
                   demo_console_token=body.get('demo_console_token'),slot_ros_owner=body.get('slot_ros_owner'))
    validate_request(backend.root,request)
    result = backend.manual_pose_prepare(request)
    return dict(result,saved_pose=row,requested_speed=float(request['native_velocity_rad_s']),speed_unit='rad/s')


def require_zero(joints, error):
    if (len(joints)!=len(JOINTS)
            or any(not math.isfinite(value) or abs(value)>ARRIVAL_TOLERANCE_RAD for value in joints)):
        raise RuntimeError(error)
