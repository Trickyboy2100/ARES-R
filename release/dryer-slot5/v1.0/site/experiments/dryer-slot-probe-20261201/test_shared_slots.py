"""Offline regression: fake camera/controller, no network or native execution."""
import json
from pathlib import Path
import sys
import tempfile
import types
from unittest.mock import patch
import numpy as np
from scipy.spatial.transform import Rotation

def transform(xyz, rpy):
    t = np.eye(4)
    t[:3, :3] = Rotation.from_euler('xyz', rpy).as_matrix()
    t[:3, 3] = xyz
    return t

stub = types.ModuleType('pregrasp')
stub.EpicClient = object
stub.detection_dict = lambda x: x
stub.transform_xyz_rpy = transform
sys.modules['pregrasp'] = stub
import dryer_actions as a
from slot_parameters import SLOT_KEYS, function_code

slots = {key: dict(offset_frame='DETECTION', offset_m_rad=[n*.01, n*.02, n*.03, 0, 0, 0]) for n,key in SLOT_KEYS.items()}
detection = dict(success=True, pose=dict(values=[.7, -.2, .9, 0, np.pi/2, 0]))
data = {'config/system.json': {'epic': {}}, 'worklog/runtime/operations/state.json': {'dryer': {'slots': slots}}, 'config/robot_world.json': {'arms': {'right': {'base_xyz_m': [0,0,0], 'base_rpy_rad': [0,0,0]}}}, 'config/jaka_mini2_motion.site.json': {'lower_rad': [-6]*6, 'upper_rad': [6]*6}, 'config/tray_to_groove_v2.json': {'grasp_verification': {'maximum_readback_spread_raw': 5, 'minimum_hold_above_closed_raw': 10}}}
class Camera:
    def __init__(self, cfg): pass
    def _detect_profile(self, *args):
        calls.append(('scan',))
        return detection

def move(t, mode, **kw):
    calls.append(('move', t.copy(), mode, kw.get('linear_speed_mm_s',20)))
def center(out, stage):
    calls.append(('center',stage))
    return {'plan_id':'mock'}
def grip(raw):
    calls.append(('grip', raw))
    return 200 if raw == 0 else raw

def native(cmd, **kw):
    assert Path(cmd[0]).name == 'withdraw'
    values = [float(x) for x in Path(cmd[1]).read_text().split()]
    assert values[-1] == 70
    calls.append(('withdraw',))

def rpc(method, *args):
    assert method == 'manual_gripper' and args[0]['operation'] == 'read'
    return {'state':'SUCCEEDED','actual_raw':200}

with tempfile.TemporaryDirectory() as tmp, patch.multiple(a, ROOT=Path(tmp), load=lambda p:data[p], EpicClient=Camera, move=move, move_low_center=center, grip=grip, rpc=rpc, check_native=lambda env:None), patch.object(a.subprocess,'run',native), patch.object(a.time,'sleep',lambda _:None):
    for n in range(1,7):
        args=types.SimpleNamespace(slot=n,execute=True,check_runtime=False)
        calls=[]
        a.run_fetch(args)
        assert [x[0] for x in calls] == ['scan','grip','move','move','grip','withdraw','center']
        grasp=transform(detection['pose']['values'][:3],detection['pose']['values'][3:]) @ transform(slots[SLOT_KEYS[n]]['offset_m_rad'][:3],[0,0,0])
        assert np.allclose(calls[3][1],grasp)
        assert np.allclose(calls[2][1][:3,3],grasp[:3,3]-.055*grasp[:3,2])
        assert calls[2][3] == 80 and calls[3][3] == 20
        calls=[]
        a.run_place(args)
        assert [x[0] for x in calls] == ['center','scan','move','move','grip','move','center']
        assert np.allclose(calls[2][1][:3,3],grasp[:3,3]+[0,0,.07])
        assert np.allclose(calls[3][1],grasp)
        assert calls[2][3]==80 and calls[3][3]==20
        result=list((Path(tmp)/'worklog/evidence'/function_code('P',n)).glob('*/result.json'))[0]
        assert json.loads(result.read_text())['state']=='COMPLETED'
print('PASS: all 12 flows, slot transforms, motion order, speeds, shared 70mm, logs; hardware mocked')
