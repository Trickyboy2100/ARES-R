"""Validate opt-in binding and stop/failure propagation with fake motion driver."""
import importlib.util,sys,tempfile,json,types
from pathlib import Path
from unittest.mock import patch
source=Path(sys.argv[1])
spec=importlib.util.spec_from_file_location('ares_r.motion.manual_pose_sequence',source)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
body=dict(sequence_scope='DRYER_B_V1',control_mode='JAKA_MOVEL',arm='right',frame='BODY',translation_unit='m',rotation_unit='rad',linear_speed_mm_s=100,sequence_body_poses=[[.7,-.2,.9,0,0,0],[.75,-.2,.9,0,0,0]])
for bad in ({'arm':'left'},{'control_mode':'CUROBO_SERVOJ'},{'sequence_scope':'other'},{'translation_unit':'mm'},{'sequence_body_poses':[[float('nan')]*6]*2}):
 with patch.object(m,'sha',return_value='hash'):
  try:m.bind_sequence(dict(target_body_m_rad=body['sequence_body_poses'][0],files={}),dict(body,**bad),Path('/tmp'));raise AssertionError('invalid binding accepted')
  except ValueError:pass
with patch.object(m,'sha',return_value='hash'):
 manifest=dict(target_body_m_rad=body['sequence_body_poses'][0],files={})
 m.bind_sequence(manifest,body,Path('/tmp'))
 assert manifest['sequence_body_poses']==body['sequence_body_poses'] and len(manifest['files'])==4
calls=[]
class Session:
 def __init__(self,*args,**kwargs):self.process=None;self.snapshot=lambda arm:None;calls.append('open')
 def __enter__(self):return self
 def __exit__(self,*args):calls.append('close')
class Driver:
 def __init__(self,*args,**kwargs):pass
class Motion:
 def __init__(self,*args):pass
 def prepare(self,segment,out):calls.append('prepare');return {}
 def execute(self,segment,prepared,out):calls.append('execute');raise RuntimeError('TEST_CONTROLLER_FAULT')
with tempfile.TemporaryDirectory() as tmp,patch.multiple(m,JakaMotionSession=Session,JakaMoveLDriver=Driver,StageMotion=Motion):
 root=Path(tmp);provider=types.SimpleNamespace(root=root,stop=root/'stop',invalidate_scene=lambda reason:None)
 try:m.execute_sequence(provider,manifest,root/'out');raise AssertionError('failure swallowed')
 except RuntimeError as e:assert str(e)=='TEST_CONTROLLER_FAULT'
 assert calls==['open','prepare','execute','close']
 calls.clear();provider.stop.write_text('STOP')
 try:m.execute_sequence(provider,manifest,root/'stopped');raise AssertionError('stop ignored')
 except RuntimeError as e:assert str(e)=='STOP_REQUESTED'
 assert calls==['open','close']
print('PASS: explicit scoped binding, invalid pose/units rejected, first failure stops entire sequence, stop prevents dispatch')

# Readback timing and failure tests use a virtual clock, no serial or hardware.
class Clock:
 def __init__(self):self.t=0.0
 def monotonic(self):return self.t
 def sleep(self,s):self.t+=s
class Grip:
 def __init__(self,*a):pass
 def move_to(self,target):sent.append((target,clock.t))
 def position(self):
  times.append(clock.t)
  return readings.pop(0) if len(readings)>1 else readings[0]
for readings,target,ok in [([425,400],400,True),([200]*4,0,True),([0]*4,0,False),([425],400,False)]:
 clock=Clock();sent=[];times=[]
 with tempfile.TemporaryDirectory() as tmp,patch.object(m,'time',clock),patch('ares_r.adapters.serial_gripper.SerialGripper',Grip):
  root=Path(tmp);(root/'config').mkdir()
  (root/'config/tray_to_groove_v2.json').write_text(json.dumps({'grasp_verification':{'maximum_readback_spread_raw':20,'minimum_hold_above_closed_raw':20}}))
  p=types.SimpleNamespace(root=root,stop=root/'stop',config={'grippers':{'right':{}}},invalidate_scene=lambda _:None)
  try:m.gripper_stage(p,{'position_raw':target},root/'grip.json');assert ok
  except RuntimeError:assert not ok
  assert len(sent)==1 and times[0]>=.5
  assert (json.loads((root/'grip.json').read_text())['state']=='PASS')==ok
print('PASS: one gripper command, delayed fresh reads, convergence, empty-grasp rejection, timeout')
# Specialized ingress has three moves before release, followed by two exit moves.
with patch.object(m,'sha',return_value='hash'):
 for count,release in [(4,2),(5,3)]:
  b=dict(body,sequence_body_poses=[body['sequence_body_poses'][0]]*count,
         sequence_grippers=[{'before_segment':release,'position_raw':400}])
  mf=dict(target_body_m_rad=b['sequence_body_poses'][0],files={})
  m.bind_sequence(mf,b,Path('/tmp'))
  assert mf['sequence_grippers'][0]['before_segment']==count-2
  b['sequence_grippers'][0]['before_segment']=release-1
  try:m.bind_sequence(mf,b,Path('/tmp'));raise AssertionError('early release allowed')
  except ValueError:pass
print('PASS: ordinary and specialized place release only after final descent')
