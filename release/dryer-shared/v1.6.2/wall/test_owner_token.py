import sys,types,os,json
from unittest.mock import patch
stub=types.ModuleType('pregrasp');stub.EpicClient=object;stub.detection_dict=lambda x:x;stub.transform_xyz_rpy=lambda *a:None;sys.modules['pregrasp']=stub
import dryer_actions as a
class Reply:
 def __enter__(self):return self
 def __exit__(self,*a):pass
 def read(self):return b'{}'
seen=[]
def fake(req,**kw):seen.append(json.loads(req.data));return Reply()
b={'plan_id':'x'}
with patch.object(a,'urlopen',fake),patch.dict(os.environ,{'ARES_R_DEMO_CONSOLE_TOKEN':'test-owned-token'}):a.rpc('manual_pose_execute',b)
assert seen[-1]['args'][0]['demo_console_token']=='test-owned-token' and 'demo_console_token' not in b
with patch.object(a,'urlopen',fake),patch.dict(os.environ,{},clear=True):a.rpc('manual_pose_execute',b)
assert 'demo_console_token' not in seen[-1]['args'][0]
print('PASS: scoped owner token propagated; terminal request unchanged')
