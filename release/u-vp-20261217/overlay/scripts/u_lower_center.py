"""Right-arm TCP15 U start. Controller angles are absolute, including wrist turns."""
import json
import math
import sys
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation

# 42b1a49517864415b95a776373ddb745 ARRIVED, independently checked against
# the observed start of 4115889379cd4470ba41297c62497cfa in successful RU0F0.
NAME='u_lower_center_tcp15_v1'
KIND='U_LOWER_CENTER_FIXED_MOVEJ_V1'
Q=[-1.3159243327797165,0.5693770567380959,0.709243931839387,
   0.7541040189626737,1.6037530790396615,-2.757630482084204]
POSE=[.36024603265810795,-.10841377586541506,.8964205315404928,-math.pi/2,0.,0.]
SPEED=.15

def validate(body):
    fields=dict(arm='right',control_mode='JAKA_MOVEJ',frame='BODY',translation_unit='m',
                rotation_unit='rad',u_return_preset=NAME,joint_speed_rad_s=SPEED)
    if (set(body)!=set(fields)|{'pose'} or any(body[k]!=v for k,v in fields.items())
            or not np.allclose(body['pose'],POSE,atol=1e-10,rtol=0)):
        raise ValueError('U_RETURN_REQUEST_INVALID')

def check_target(t):
    t=np.asarray(t)
    if (t.shape!=(4,4) or not np.isfinite(t).all() or np.linalg.norm(t[:3,3]-POSE[:3])>.0005 or
            Rotation.from_matrix(t[:3,:3].T@Rotation.from_euler('xyz',POSE[3:]).as_matrix()).magnitude()>math.radians(.1)):
        raise ValueError('U_RETURN_TCP_MISMATCH')

def check_path(start,limits,check,stop):
    lo,hi=map(np.asarray,(limits['lower_rad'],limits['upper_rad']))
    pad=float(limits['soft_limit_margin_rad'])
    start=np.asarray(start)
    if start.shape!=(6,) or not np.isfinite(start).all():
        raise ValueError('U_RETURN_INVALID_START')
    count=max(2,math.ceil(max(abs(np.degrees(Q-start))))+1)
    for row in np.linspace(start,Q,count):
        if stop.exists():raise RuntimeError('STOP_REQUESTED')
        if np.any(row<lo+pad) or np.any(row>hi-pad):raise ValueError('U_RETURN_JOINT_LIMIT')
        check(row)
    return count

def verify(root,before,stop,previous=None):
    import yaml
    from ares_r.motion.tcp_profile import load_site_tcp,xyz_rpy_matrix
    from ares_r.adapters.jaka_sdk import JakaSdkArm,_value
    from ares_r.motion.controller_read_lease import controller_read_lease
    sys.path.insert(0,str(root/'ros/current/robot-runtime/backend'))
    from u14_path import robot_geometry
    read=lambda k:json.loads((root/k).read_text())
    cfg,world=read('config/system.json'),read('config/robot_world.json')
    profile=load_site_tcp(root)
    actual=before['arms']['right']
    if actual['tool_id']!=15:raise RuntimeError('U_RETURN_TCP15_REQUIRED')
    profile.right.require(dict(actual,controller_ip=cfg['jaka']['arms']['right']['ip']))
    def connect(side):return JakaSdkArm(side,cfg['jaka']['arms'][side],cfg['jaka'])
    with controller_read_lease('/tmp/ares-r-left-servo.lock'):
        left=connect('left')
        try:
            ql=np.asarray(left.joint_position())
            if ql.shape!=(6,) or not np.isfinite(ql).all() or _value(left.robot.get_tool_id(),'left tool')!=profile.left.slot:
                raise RuntimeError('U_RETURN_LEFT_UNKNOWN')
        finally:left.close()
    if previous is not None and not np.allclose(previous['left_rad'],ql,atol=.003,rtol=0):
        raise RuntimeError('U_RETURN_LEFT_MOVED')
    with controller_read_lease():
        right=connect('right')
        try:
            if _value(right.robot.get_tool_id(),'right tool')!=15:raise RuntimeError('U_RETURN_TCP15_REQUIRED')
            fk=_value(right.robot.kine_forward(list(Q)),'U return FK')
        finally:right.close()
    arm=world['arms']['right']
    check_target(xyz_rpy_matrix(arm['base_xyz_m']+arm['base_rpy_rad'])@xyz_rpy_matrix(fk,mm=True))
    robot=yaml.safe_load((root/cfg['curobo']['robot_yaml']).read_text())
    check=robot_geometry(read(cfg['robot_collision']['model']),world,
        robot.get('robot_cfg',robot)['kinematics']['self_collision_ignore'],
        read('config/u0_model_frames.json'),profile,ql)
    start=actual['joints_rad']
    n=check_path(start,read('config/jaka_mini2_motion.site.json'),check,stop)
    return dict(left_rad=ql.tolist(),delta_deg=np.degrees(Q-np.asarray(start)).tolist(),
                samples=n,environment_checked=False,model='joint_interpolation')

def arrival(root):
    from ares_r.motion.mirror_native import snapshot
    from ares_r.motion.tcp_profile import load_site_tcp,xyz_rpy_matrix
    a=snapshot(root/'native/jaka_joint_mirror','right')
    load_site_tcp(root).right.require(a)
    if not np.allclose(a['actual_rad'],Q,atol=.000873,rtol=0):
        raise RuntimeError('U_RETURN_WRIST_MISMATCH')
    arm=json.loads((root/'config/robot_world.json').read_text())['arms']['right']
    check_target(xyz_rpy_matrix(arm['base_xyz_m']+arm['base_rpy_rad'])@xyz_rpy_matrix(a['tcp_mm_rad'],mm=True))
    return a['actual_rad']
