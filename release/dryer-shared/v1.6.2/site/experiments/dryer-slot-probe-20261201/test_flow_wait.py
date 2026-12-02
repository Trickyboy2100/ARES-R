"""No hardware: stationary sampling and no-op saved-pose regression."""
import json,sys,types,tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from scipy.spatial.transform import Rotation
stub=types.ModuleType('pregrasp');stub.EpicClient=object;stub.detection_dict=lambda x:x

def transform(xyz,rpy):
 t=np.eye(4);t[:3,:3]=Rotation.from_euler('xyz',rpy).as_matrix();t[:3,3]=xyz;return t
stub.transform_xyz_rpy=transform;sys.modules['pregrasp']=stub
import dryer_actions as a
a._TIMING_DIR=None
for moving_prefix in (False,True):
 calls=[];samples=[0,0.05,0.08,0.09] if not moving_prefix else [0,0.2,0.25,0.27,0.28]
 class Session:
  def __init__(self,*args,**kwargs):assert kwargs['allow_execute'] is False;calls.append('login')
  def __enter__(self):return self
  def __exit__(self,*args):calls.append('close')
  def snapshot(self,arm):
   calls.append('read');return dict(actual_rad=[np.deg2rad(samples.pop(0))]*6,in_position=True)
 module=types.ModuleType('ares_r.motion.jaka_session');module.JakaMotionSession=Session
 with patch.dict(sys.modules,{'ares_r.motion.jaka_session':module}),patch.object(a.time,'sleep'):
  a.wait_stable()
 assert calls.count('login')==calls.count('close')==1 and not samples
# Controller/session error must be propagated, without retry or movement.
class BadSession:
 def __init__(self,*args,**kw):raise RuntimeError('CONTROLLER_NOT_HEALTHY')
module.JakaMotionSession=BadSession
with patch.dict(sys.modules,{'ares_r.motion.jaka_session':module}):
 try:a.wait_stable();raise AssertionError('should fail')
 except RuntimeError as e:assert 'CONTROLLER_NOT_HEALTHY' in str(e)
state=dict(tcp_mm_rad=[100,200,300,0,0,0],tool_id=3,tool_mm_rad=[0]*6,in_position=True,controller_health_passed=True)
pose=dict(T_body_tcp=transform([.1,.2,.3],[0,0,0]).tolist(),tool_id=3,tool_mm_rad=[0]*6)
config={'config/manual_saved_poses.json':{'poses':{'right/lower_center':pose}},'config/robot_world.json':{'arms':{'right':{'base_xyz_m':[0,0,0],'base_rpy_rad':[0,0,0]}}}}
for offset,stage,skip in ((0,'start',True),(2,'start',False),(0,'finish',False)):
 current=dict(state,tcp_mm_rad=[100+offset,200,300,0,0,0])
 with tempfile.TemporaryDirectory() as tmp,patch.multiple(a,wait_stable=lambda:current,load=lambda p:config[p]),patch.object(a,'rpc',return_value={'plan_id':'p'}) as rpc,patch.object(a,'execute_prepared') as execute:
  result=a.move_lower_center(Path(tmp),stage)
  assert bool(result.get('skipped'))==skip
  assert execute.call_count==rpc.call_count==(0 if skip else 1)
print('PASS: one connection/four reads; reset on movement; health fail-stop; fresh no-op only at start; all other targets execute')
