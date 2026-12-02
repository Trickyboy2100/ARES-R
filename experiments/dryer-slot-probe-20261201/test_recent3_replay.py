"""Replay recorded camera responses; never contact camera or controller."""
import contextlib,io,json,sys,tempfile,types
from pathlib import Path
from unittest.mock import patch
import numpy as np
from scipy.spatial.transform import Rotation
stub=types.ModuleType('pregrasp');stub.EpicClient=object;stub.detection_dict=lambda x:x

def transform(xyz,rpy):
 t=np.eye(4);t[:3,:3]=Rotation.from_euler('xyz',rpy).as_matrix();t[:3,3]=xyz;return t
stub.transform_xyz_rpy=transform;sys.modules['pregrasp']=stub
import dryer_actions as a
from slot_parameters import SLOT_KEYS
root=Path(sys.argv[1]);cases=[]
for batch in (1,2,3):
 context=json.loads((root/f'batch-{batch}/context.json').read_text())
 seq=[s for p in sorted((root/f'batch-{batch}').glob('pair-*.json')) for s in json.loads(p.read_text())['samples']]
 for slot,key in SLOT_KEYS.items():
  for start in range(0,15,2):
   window=seq[start:start+6];expected=None
   for i in range(1,6):
    if window[i]['state']!='SUCCESS':continue
    for j in range(i-1,max(-1,i-3),-1):
     if window[j]['state']!='SUCCESS':continue
     x,y=[np.asarray(window[k]['targets_body'][key]) for k in (j,i)]
     if np.linalg.norm(x[:3,3]-y[:3,3])*1000<=5+1e-9 and np.degrees(Rotation.from_matrix(x[:3,:3].T@y[:3,:3]).magnitude())<=2+1e-9:
      expected=i+1;break
    if expected:break
   taken=[]
   class Camera:
    def __init__(self,cfg):pass
    def _detect_profile(self,*args):
     assert self.detection_max_attempts==1
     d=window[len(taken)]['detection'];taken.append(d);return d
   config={'config/system.json':{'epic':{'task_profiles':{'right_place_rightmost':context['profile']}}},'config/robot_world.json':{'arms':{'right':context['mount']}},'worklog/runtime/operations/state.json':{'dryer':{'slots':context['slots']}}}
   with tempfile.TemporaryDirectory() as tmp,patch.multiple(a,load=lambda p:config[p],EpicClient=Camera),contextlib.redirect_stdout(io.StringIO()):
    try:
     detection,_,_,target=a.scan_slot(slot,Path(tmp))
     assert expected is not None
     assert detection['request_id']==window[expected-1]['detection']['request_id']
     assert np.allclose(target,window[expected-1]['targets_body'][key])
    except RuntimeError as error:
     assert expected is None and 'DETECTION_SAMPLES_EXHAUSTED' in str(error)
    assert len(taken)==(expected or 6)
    report=json.loads((Path(tmp)/'detection-pairs.json').read_text())
    assert all('request_elapsed_s' in s and 'timings' in s for s in report['samples'])
   cases.append(dict(batch=batch,slot=slot,start=start+1,selected=expected,requests=len(taken)))
# Instrumentation preserves calls and return values, including nested connect timing.
class FakeTransport:
 def _connect(self):return 'connected'
 def _exchange(self,cmd):assert self._connect()=='connected';return cmd
 def _parse_pose(self,raw):return raw
c=FakeTransport();timings=a.instrument_detection(c)
assert c._parse_pose(c._exchange('320'))=='320'
assert set(timings)=={'connect_s','exchange_s','parse_s'}
assert timings['exchange_s']>=timings['connect_s']>=0
print(json.dumps(dict(replay_cases=len(cases),passed=len(cases),all_six_slots=True,hardware_calls=0,notes='Overlapping windows; software regression, not independent statistical trials')))
