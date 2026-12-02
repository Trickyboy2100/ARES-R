#!/usr/bin/env python3
"""Manual target preparation/execution. No motion without explicit --execute."""
import argparse,json,os,sys,time,hashlib,copy,subprocess,signal
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'release/ros1-demo02-dual-center-restore')]
import numpy as np
from ares_r.motion.manual_pose import manual_pose_payload
from ares_r.perception.robot_collision import transform_xyz_rpy
from scipy.spatial.transform import Rotation
from dual_center_restore.live import LiveProvider,save
from dual_center_restore.core import digest
from ares_r.motion.native_execution_package import package_native_preview
from ares_r.operations import OperationsRegistry

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def direct_observe(p,arm):
 from ares_r.motion.mirror_native import snapshot
 from ares_r.adapters.amr_http import AmrHttpBase
 actual=snapshot(ROOT/'native/jaka_joint_mirror',arm);mount=p.world['arms'][arm]
 T=transform_xyz_rpy(mount['base_xyz_m'],mount['base_rpy_rad'])@transform_xyz_rpy(np.asarray(actual['tcp_mm_rad'][:3])*.001,actual['tcp_mm_rad'][3:])
 base=AmrHttpBase(p.config['base'])._request('GET','/robot/status')
 if base['state']['current']['state']!='IDLE':raise RuntimeError('BASE_NOT_IDLE')
 return dict(arms={arm:dict(arm=arm,joints_rad=actual['actual_rad'],T_body_tcp=T.tolist(),tool_id=actual['tool_id'],tool_mm_rad=actual['tool_mm_rad'])},base=base,captured_at_unix=time.time())
def direct_start_check(before,after,arm):
 from ares_r.motion.slam_policy import read_policy
 a,b=before['arms'][arm],after['arms'][arm]
 if max(abs(x-y) for x,y in zip(a['joints_rad'],b['joints_rad']))>.001:raise RuntimeError('MANUAL_START_CHANGED')
 if a['tool_id']!=b['tool_id'] or a['tool_mm_rad']!=b['tool_mm_rad']:raise RuntimeError('MANUAL_TOOL_CHANGED')
 old,new=before['base'],after['base'];policy=read_policy(ROOT)
 if old['info']['mapId']!=new['info']['mapId'] or any(old['log'].get(k)!=new['log'].get(k) for k in ('id','queueId')):raise RuntimeError('BASE_CHANGED')
 delta=np.linalg.norm([float(old['info'][k])-float(new['info'][k]) for k in ('x','y')]);yaw=abs((float(old['info']['yawNumber'])-float(new['info']['yawNumber'])+180)%360-180)
 if not before.get('body_local_slam_diagnostic',False) and (delta>policy['translation_tolerance_m'] or yaw>policy['yaw_tolerance_deg']):raise RuntimeError('BASE_POSE_CHANGED')
def main():
 arg=argparse.ArgumentParser();arg.add_argument('--input',type=Path,required=True);arg.add_argument('--output',type=Path,required=True);arg.add_argument('--execute',action='store_true');a=arg.parse_args()
 a.output.mkdir(parents=True,exist_ok=False);p=LiveProvider(ROOT,a.output);p.stop=Path(os.environ.get('ARES_R_ABORT_FILE',str(a.output/'stop.request')))
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,lambda *_:p.stop.write_text('OPERATOR_STOP'))
 body=json.loads(a.input.read_text());mode=body['control_mode'];arm=body['arm'];assert arm in ('left','right') and mode in ('JAKA_MOVEJ','JAKA_MOVEL','CUROBO_SERVOJ')
 requested=body.get('manifest',body)
 for key,attribute in (('native_velocity_rad_s','velocity'),('native_acceleration_rad_s2','acceleration')):
  value=float(requested.get(key,getattr(p,attribute)))
  if not np.isfinite(value) or not 0<value<=getattr(p,attribute):raise ValueError('NATIVE_LIMIT_OVERRIDE_INVALID')
  setattr(p,attribute,value)
 binary=ROOT/'native/jaka_manual_pose';before=p.observe_both() if mode=='CUROBO_SERVOJ' else direct_observe(p,arm);p.central=OperationsRegistry(ROOT).read()['policy']['central_exclusion']
 if a.execute:
  manifest=body['manifest'];p.body_local_slam_diagnostic=manifest.get('body_local_slam_diagnostic',False);assert time.time()<=manifest['expires_at_unix'],'MANUAL_PLAN_EXPIRED'
  assert digest(manifest)==body['manifest_hash'],'MANIFEST_CHANGED'
  for file,h in manifest['files'].items():assert sha(file)==h,'FILE_CHANGED '+file
  if mode=='CUROBO_SERVOJ':p.check_observation(manifest['observation'],before)
  else:direct_start_check(dict(manifest['observation'],body_local_slam_diagnostic=p.body_local_slam_diagnostic),before,arm)
  if mode=='CUROBO_SERVOJ':
   context=manifest['context'];context['rows']={k:np.asarray(v) for k,v in context['rows'].items()};p.activate_execution_context(context);p.execution_arms=(arm,);p.execute_pair(context['plans'],digest(context['proof']))
  elif manifest.get('sequence_body_poses'):
   from ares_r.motion.manual_pose_sequence import execute_sequence
   execute_sequence(p,manifest,a.output)
  else:
   p.invalidate_scene('MANUAL_JAKA_START');dest=a.output/'native.jsonl'
   with dest.open('x') as out:
    proc=subprocess.Popen([str(binary),'execute',manifest['controller_ip'],manifest['native_input'],str(p.stop)],stdout=out,stderr=subprocess.STDOUT);p.children=[proc]
    while proc.poll() is None:
     if p.stop.exists():proc.send_signal(signal.SIGTERM)
     time.sleep(.1)
    assert proc.returncode==0,'JAKA_EXECUTION_FAILED: '+dest.read_text()[-800:]
  p.invalidate_scene('MANUAL_ARRIVAL');save(a.output/'result.json',dict(success=True,state='ARRIVED',arm=arm,control_mode=mode));return
 target=manual_pose_payload(body,p.world);pose=target['goal_pose_body_m_rad'];b=p.world['arms'][arm];T=np.linalg.inv(transform_xyz_rpy(b['base_xyz_m'],b['base_rpy_rad']))@transform_xyz_rpy(pose[:3],pose[3:]);base_pose=(T[:3,3]*1000).tolist()+Rotation.from_matrix(T[:3,:3]).as_euler('xyz').tolist()
 actual=before['arms'][arm];motion='MoveL' if mode=='JAKA_MOVEL' else 'MoveJ';speed=float(body.get('linear_speed_mm_s',20) if motion=='MoveL' else body.get('joint_speed_rad_s',.2));acc=100 if motion=='MoveL' else .2
 def input_text(q):return ' '.join(map(str,actual['joints_rad']+[actual['tool_id']]+actual['tool_mm_rad']+base_pose))+f' {motion} {speed} {acc} '+' '.join(map(str,q))+'\n'
 path=a.output/'controller-input.txt';path.write_text(input_text([0]*6));ip='192.168.99.100' if arm=='left' else '192.168.99.101'
 t=time.monotonic();probe=subprocess.run([str(binary),'prepare',ip,str(path),str(p.stop)],capture_output=True,text=True,timeout=20)
 if probe.returncode:raise RuntimeError('CONTROLLER_IK_FAILED: '+probe.stdout+probe.stderr)
 q=json.loads(probe.stdout.splitlines()[-1])['goal_joints_rad'];path.write_text(input_text(q));files={str(path):sha(path),str(binary):sha(binary)};context=None
 if mode=='CUROBO_SERVOJ':
  scene=p.scan(before);goal=dict(arm=arm,joints_rad=q,T_body_tcp=transform_xyz_rpy(pose[:3],pose[3:]).tolist(),tool_id=actual['tool_id']);plans={arm:p.plan(arm,before,scene,goal)};inactive='left' if arm=='right' else 'right';other=p.observation['arms'][inactive]
  site=json.loads((ROOT/'config/jaka_mini2_motion.site.json').read_text());text,audit=package_native_preview([other['joints_rad']]*5,.08,site,tool_id=other['tool_id'],controller_tool_pose_mm_rad=other['tool_mm_rad'],captured_at_unix=p.observation['captured_at_unix'],speed_ceiling_rad_s=p.velocity,accel_ceiling_rad_s2=p.acceleration,tracking_stop_threshold_deg=1.5)
  lines=text.splitlines();plans[inactive]=dict(arm=inactive,points=[other['joints_rad']]*5,header_lines=lines[:4],scene_snapshot_id=scene[inactive]['scene_snapshot_id'],hard_validity={'hard_valid':True})
  p.validate_pair(plans,scene,before);context=p.capture_execution_context();context['rows']={k:v.tolist() for k,v in context['rows'].items()}
  for side in ('left','right'):f=p.phase_dir/(side+'-native.txt');files[str(f)]=sha(f)
  files[str(p.binary)]=sha(p.binary)
 binding=body.get('saved_pose_binding')
 if binding:
  source=ROOT/binding['source']
  if sha(source)!=binding['source_sha256']:raise ValueError('SAVED_POSE_CHANGED_REPREPARE')
  files[str(source)]=binding['source_sha256']
 files.update(p.file_binding)
 manifest=dict(native_velocity_rad_s=p.velocity,native_acceleration_rad_s2=p.acceleration,body_local_slam_diagnostic=body.get('base_monitor_mode')=='BODY_LOCAL_SLAM_DIAGNOSTIC',arm=arm,control_mode=mode,files=files,observation=p.observation if context else before,context=context,controller_ip=ip,native_input=str(path),expires_at_unix=time.time()+300,target_body_m_rad=pose,target_arm_base_mm_rad=base_pose,goal_joints_rad=q)
 if 'sequence_body_poses' in body:
  from ares_r.motion.manual_pose_sequence import bind_sequence
  bind_sequence(manifest,body,ROOT)
 result=dict(success=True,prepared=True,arm=arm,control_mode=mode,manifest=manifest,manifest_hash=digest(manifest),elapsed_s=time.monotonic()-t,preview_kind='CUROBO_FULL_TRAJECTORY' if context else 'CONTROLLER_IK_ONLY_NO_POINTCLOUD_COLLISION_CHECK')
 save(a.output/'prepared.json',result);print(json.dumps({k:v for k,v in result.items() if k!='manifest'}),flush=True)
if __name__=='__main__':main()
