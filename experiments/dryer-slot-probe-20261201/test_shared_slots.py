"""Offline regression: fake camera/controller, no network or native execution."""
import json
from pathlib import Path
import sys
import tempfile
import types
import copy
import uuid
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
        assert self.detection_max_attempts == 1
        return dict(detection, request_id=uuid.uuid4().hex)

def move(t, mode, **kw):
    calls.append(('move', t.copy(), mode, kw.get('linear_speed_mm_s',a.runtime_settings()['movel_speed_mm_s'])))
def sequence(targets,out,stage,*,grippers=None):
    a._LAST_PLAN_ID="mock-owned-plan"
    ops={v["before_segment"]:v["position_raw"] for v in (grippers or [])}
    for i,t in enumerate(targets):
        if i in ops:grip(ops[i])
        move(t,"JAKA_MOVEL")
    if len(targets) in ops:grip(ops[len(targets)])
    return {"plan_id":"mock"}

def center(out, stage):
    calls.append(('center',stage))
    return {'plan_id':'mock'}
def grip(raw, out=None):
    calls.append(('grip', raw))
    return 200 if raw == 0 else raw

def native(cmd, **kw):
    assert Path(cmd[0]).name == 'withdraw_flow'
    tokens = Path(cmd[1]).read_text().split()
    if "SPECIALIZATION_V1" in tokens:
        split=tokens.index("SPECIALIZATION_V1")
        assert np.allclose(list(map(float,tokens[split+1:split+4])),[0,-100,0])
        assert np.isclose(float(tokens[split+4]),np.pi/4)
        tokens=tokens[:split]
    values = [float(x) for x in tokens]
    assert values[-8] == 70 and values[-1] == 100
    assert np.allclose(values[-7:-4],[100,200,300])
    calls.append(('withdraw',))

def rpc(method, *args):
    assert method == 'manual_gripper' and args[0]['operation'] == 'read'
    return {'state':'SUCCEEDED','actual_raw':200}

with tempfile.TemporaryDirectory() as tmp, patch.multiple(a, ROOT=Path(tmp), load=lambda p:data[p], EpicClient=Camera, move=move, move_sequence=sequence, lower_center_target=lambda:transform([.1,.2,.3],[0,0,0]), move_lower_center=center, grip=grip, rpc=rpc, check_native=lambda env:None), patch.object(a.subprocess,'run',native), patch.object(a.time,'sleep',lambda _:None):
    for n in range(1,7):
        args=types.SimpleNamespace(slot=n,execute=True,check_runtime=False)
        calls=[]
        a.run_fetch(args)
        assert [x[0] for x in calls] == ['scan','scan','grip','move','move','grip','withdraw']
        grasp=transform(detection['pose']['values'][:3],detection['pose']['values'][3:]) @ transform(slots[SLOT_KEYS[n]]['offset_m_rad'][:3],[0,0,0])
        assert np.allclose(calls[4][1],grasp)
        assert np.allclose(calls[3][1][:3,3],grasp[:3,3]-.055*grasp[:3,2])
        assert calls[3][3] == 100 and calls[4][3] == 100
        calls=[]
        a.run_place(args)
        special=n in (1,2,3,4)
        expected=['center','scan','scan','move']+(['move'] if special else [])+['move','grip','move','move']
        assert [x[0] for x in calls]==expected
        above=grasp.copy();above[2,3]+=.07
        if special:
            expected_pre=above[:3,3]+[-.1,(-.1 if n in (1,4) else 0),0]
            assert np.allclose(calls[3][1][:3,3],expected_pre)
            assert np.allclose(calls[4][1],above)
        else:assert np.allclose(calls[3][1],above)
        grasp_index=5 if special else 4
        assert np.allclose(calls[grasp_index][1],grasp)
        assert calls[grasp_index+1]==('grip',400)
        assert all(c[3]==100 for c in calls if c[0]=='move')
        assert np.allclose(calls[-1][1],transform([.1,.2,.3],[0,0,0]))
        result=list((Path(tmp)/'worklog/evidence'/function_code('P',n)).glob('*/result.json'))[0]
        assert json.loads(result.read_text())['state']=='COMPLETED'
print('PASS: all 12 flows, slot transforms, motion order, speeds, shared 70mm, logs; hardware mocked')

# Exercise real command construction, rather than only the flow mocks.
with tempfile.TemporaryDirectory() as tmp:
    requests=[]
    def prepared(method, *args):
        requests.append((method,args))
        return {"plan_id":"mock"}
    with patch.object(a, 'wait_stable'), patch.object(a,'rpc',prepared), patch.object(a,'execute_prepared'):
        a.move(np.eye(4),'JAKA_MOVEL')
        a.move_lower_center(Path(tmp),'test')
        a.move_sequence([np.eye(4),np.eye(4)],Path(tmp),'test-sequence')
    assert all(args[0]['linear_speed_mm_s']==100 for _,args in requests)
    saved = [args[0] for method,args in requests if method == 'saved_pose_prepare']
    assert len(saved) == 1 and saved[0]['pose_id'] == 'right/lower_center'
    assert saved[0]['control_mode'] == 'JAKA_MOVEL'
    sequenced=[args[0] for method,args in requests if 'sequence_body_poses' in args[0]]
    assert len(sequenced)==1 and len(sequenced[0]['sequence_body_poses'])==2 and sequenced[0]['sequence_scope']=='DRYER_B_V1'

# The first mismatching sample is not a failure until the delayed read arrives.
for final,should_pass in [(400,True),(420,True),(425,False)]:
    requests=[];delays=[]
    def gripper_rpc(method, body):
        requests.append(body['operation'])
        if body['operation']=='set':
            return dict(state='SUCCEEDED', actual_raw=425, target_reached=False)
        return dict(state='SUCCEEDED',actual_raw=final,target_reached=None)
    with tempfile.TemporaryDirectory() as tmp, patch.object(a,'rpc',gripper_rpc), patch.object(a.time,'sleep',delays.append):
        try:
            assert a.grip(400,Path(tmp))==final
            assert should_pass
        except RuntimeError as error:
            assert not should_pass and 'GRIPPER_ARRIVAL_FAILED' in str(error)
        assert requests==['set','read'] and delays==[0.5]
        assert (Path(tmp)/'gripper-commands.jsonl').exists()

# Recent-three policy: latest sample wins; no hidden retries or expired candidates.
def sample(x_mm=0, yaw=0, success=True, identity=None):
    d=copy.deepcopy(detection)
    d['request_id']=identity or uuid.uuid4().hex
    d['success']=success
    d['error']='test-no-match' if not success else ''
    d['pose']['values']=[x_mm/1000,0,0,0,0,yaw]
    return d

def check_pair_sequence(samples, expected_count, accepted_sample=None):
    taken=[]
    class SequenceCamera:
        def __init__(self,cfg):pass
        def _detect_profile(self,*args):
            assert self.detection_max_attempts==1
            d=samples[len(taken)];taken.append(d);return d
    # Zero offset makes the comparison boundary exactly the specified distance.
    inputs=copy.deepcopy(data)
    inputs['worklog/runtime/operations/state.json']['dryer']['slots']['lower_middle']['offset_m_rad']=[0]*6
    with tempfile.TemporaryDirectory() as tmp, patch.multiple(a,load=lambda path:inputs[path],EpicClient=SequenceCamera):
        try:
            d,_,_,target=a.scan_slot(5,Path(tmp))
            assert accepted_sample is not None
            assert d['request_id']==samples[expected_count-1]['request_id']
        except RuntimeError as error:
            assert accepted_sample is None and 'DETECTION_SAMPLES_EXHAUSTED' in str(error)
        report=json.loads((Path(tmp)/'detection-pairs.json').read_text())
        assert report.get('selected_sample')==accepted_sample
        assert len(taken)==expected_count
check_pair_sequence([sample(0),sample(5)],2,2)
check_pair_sequence([sample(0),sample(6),sample(20),sample(23)],4,4)
check_pair_sequence([sample(0),sample(8),sample(1)],3,3)
check_pair_sequence([sample(0),sample(8),sample(9)],3,3)
check_pair_sequence([sample(x) for x in (0,10,20,30,40,44)],6,6)
check_pair_sequence([sample(x) for x in (0,10,20,30,40,50)],6)
check_pair_sequence([sample(success=False),sample(0),sample(0)],3,3)
check_pair_sequence([sample(0),sample(success=False),sample(0)],3,3)
# Two failed requests expire the old success; no match with request 1 at request 4.
check_pair_sequence([sample(0),sample(success=False),sample(success=False),sample(0),sample(20),sample(40)],6)
check_pair_sequence([sample(yaw=np.deg2rad(179)),sample(yaw=np.deg2rad(-179))],2,2)
check_pair_sequence([sample(yaw=np.deg2rad(y)) for y in (0,3,6,9,12,15)],6)
check_pair_sequence([sample(identity='same') for _ in range(6)],6)
malformed=sample();malformed['pose']['values']=[float('nan')]*6
check_pair_sequence([malformed for _ in range(6)],6)
print('PASS: all 12 flows, lower_center100, delayed gripper, rolling3 2/3/4/6 samples, expiry, failed/duplicate/nonfinite detections, angle wrap')
