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
# The 100 mm allowance belongs to an already authorized RV0P0 plan only.
# Never take a tolerance, family or run ID from a manual-pose request.
def v16_plan_owner(root, output, manifest_hash):
    import re
    try:
        plan_id = output.parent.name
        if not re.fullmatch('[a-f0-9]{32}', plan_id) or not manifest_hash:
            return None
        if output != root/'worklog/evidence/manual-pose'/plan_id/'execute':
            return None
        job = json.loads((root/'worklog/runtime/demo-console/job.json').read_text())
        run = job.get('run_id', '')
        if (job.get('state') != 'RUNNING' or job.get('strategy') != 'ros_slot_supervised'
                or job.get('demo_id') != 'RV0P0' or not re.fullmatch('[a-f0-9]{32}', run)):
            return None
        folder = root/'worklog/evidence/demo-console'/run
        if job.get('output') != str(folder) or (folder/'slot-terminal.json').exists():
            return None
        auth = json.loads((folder/'authorization.json').read_text())
        if (auth.get('block_id') != 'RV0P0' or not auth.get('request_id')
                or auth['request_id'] != job.get('request_id')):
            return None
        native = folder/'native-run'
        if (native/'result.json').exists():
            return None
        for filename in native.glob('*-plan.json'):
            plan = json.loads(filename.read_text())
            if (plan.get('plan_id') == plan_id and plan.get('manifest_hash') == manifest_hash
                    and plan.get('arm') == 'right' and plan.get('control_mode') == 'JAKA_MOVEL'
                    and plan.get('execution_package_ready') is True):
                return dict(run_id=run, block_id='RV0P0', plan_id=plan_id, group=filename.name[:-10])
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def check_slam_delta(old, new, policy, diagnostic, owner, output):
    import math
    def pose(base):
        info = base['info']
        return [float(info[k]) for k in ('x', 'y', 'yawNumber')]
    a, b = pose(old), pose(new)
    delta = math.hypot(a[0]-b[0], a[1]-b[1])
    yaw = abs((a[2]-b[2]+180)%360-180)
    if not math.isfinite(delta) or not math.isfinite(yaw):
        raise RuntimeError('BASE_POSE_INVALID')
    limit = .100 if owner else policy['translation_tolerance_m']
    yaw_limit = policy['yaw_tolerance_deg']
    exceeded = delta > limit or yaw > yaw_limit
    if owner:
        save(output/'slam-start.json', dict(owner, planned_xy_m_yaw_deg=a, observed_xy_m_yaw_deg=b,
             delta_mm=delta*1000, yaw_delta_deg=yaw, limit_mm=limit*1000, yaw_limit_deg=yaw_limit,
             passed=not exceeded, checked_at_unix=time.time()))
        if exceeded:
            raise RuntimeError(f'BASE_POSE_CHANGED delta={delta*1000:.3f}mm limit={limit*1000:.1f}mm '
                               f'yaw={yaw:.3f}deg limit={yaw_limit:.2f}deg')
    elif exceeded and not diagnostic:
        raise RuntimeError('BASE_POSE_CHANGED')


def direct_start_check(before,after,arm,*,owner=None,output=None):
 from ares_r.motion.slam_policy import read_policy
 a,b=before['arms'][arm],after['arms'][arm]
 from ares_r.motion.arrival_contract import start_error
 if start_error(a['joints_rad'],b['joints_rad']):raise RuntimeError('MANUAL_START_CHANGED')
 from ares_r.motion.tcp_profile import calibration_matches
 if a['tool_id']!=b['tool_id'] or not calibration_matches(a['tool_mm_rad'],b['tool_mm_rad']):raise RuntimeError('MANUAL_TOOL_CHANGED')
 old,new=before['base'],after['base'];policy=read_policy(ROOT)
 if old['info']['mapId']!=new['info']['mapId'] or any(old['log'].get(k)!=new['log'].get(k) for k in ('id','queueId')):raise RuntimeError('BASE_CHANGED')
 check_slam_delta(old,new,policy,before.get('body_local_slam_diagnostic',False),owner,output)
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
  epoch=ROOT/'worklog/runtime/manual-control-epoch'
  if body['manifest'].get('control_epoch','') != (epoch.read_text() if epoch.exists() else ''):raise RuntimeError('POWER_CHANGED_REPREPARE')
  manifest=body['manifest'];p.body_local_slam_diagnostic=manifest.get('body_local_slam_diagnostic',False);assert time.time()<=manifest['expires_at_unix'],'MANUAL_PLAN_EXPIRED'
  assert digest(manifest)==body['manifest_hash'],'MANIFEST_CHANGED'
  for file,h in manifest['files'].items():assert sha(file)==h,'FILE_CHANGED '+file
  if mode=='CUROBO_SERVOJ':p.check_observation(manifest['observation'],before)
  else:
   owner=v16_plan_owner(ROOT,a.output,body['manifest_hash']) if arm=='right' and mode=='JAKA_MOVEL' else None
   direct_start_check(dict(manifest['observation'],body_local_slam_diagnostic=p.body_local_slam_diagnostic),before,arm,owner=owner,output=a.output)
  if 'u_return' in manifest:
   import u_lower_center as u
   if arm!='right' or mode!='JAKA_MOVEJ' or manifest['goal_joints_rad']!=u.Q:raise RuntimeError('U_RETURN_BINDING_CHANGED')
   u.verify(ROOT,before,p.stop,manifest['u_return'])
  if mode=='CUROBO_SERVOJ':
   if not manifest.get('joint_zero_already_at_target'):
    context=manifest['context'];context['rows']={k:np.asarray(v) for k,v in context['rows'].items()};p.activate_execution_context(context);p.execution_arms=(arm,);p.execute_pair(context['plans'],digest(context['proof']))
  elif manifest.get('speed_binding',{}).get('session'):
   from ares_r.motion.block_speed import approach_session
   approach_session(ROOT,a.output,p,manifest['speed_binding']['ref'],manifest['native_input'],True)
  elif 'a0_transit' in manifest:
   from ares_r.motion.a0_transit import execute
   execute(ROOT,manifest,a.output,p)
  elif manifest.get('sequence_body_poses'):
   from ares_r.motion.manual_pose_sequence import execute_sequence
   execute_sequence(p,manifest,a.output)
  else:
   if manifest.get('saved_pose_speed_profile')=='WIDE_V1':
    from ares_r.motion.saved_pose_controls import WIDE_NATIVE_BINARY
    binary=ROOT/'native'/WIDE_NATIVE_BINARY
    if str(binary) not in manifest['files']:raise RuntimeError('MANUAL_SPEED_BINARY_UNBOUND')
   if 'speed_binding' in manifest:
    from ares_r.motion.block_speed import native_binary
    binary=native_binary(ROOT,'jaka_direct_speed_v2')
    if str(binary) not in manifest['files']:raise RuntimeError('BLOCK_SPEED_NATIVE_UNBOUND')
   p.invalidate_scene('MANUAL_JAKA_START');dest=a.output/'native.jsonl'
   with dest.open('x') as out:
    proc=subprocess.Popen([str(binary),'execute',manifest['controller_ip'],manifest['native_input'],str(p.stop)],stdout=out,stderr=subprocess.STDOUT);p.children=[proc]
    while proc.poll() is None:
     if p.stop.exists():proc.send_signal(signal.SIGTERM)
     time.sleep(.1)
    assert proc.returncode==0,'JAKA_EXECUTION_FAILED: '+dest.read_text()[-800:]
  result=dict(success=True,state='ARRIVED',arm=arm,control_mode=mode)
  if 'u_return' in manifest:
   result.update(actual_joints_rad=u.arrival(ROOT),target_joints_rad=u.Q,preset=u.NAME)
  if manifest.get('joint_preset')=='joint_zero':
   from ares_r.motion.saved_joint_zero import require_zero
   samples=[]
   for index in range(3):
    if index:time.sleep(.15)
    live=p.observe_both();q=live['arms'][arm]['joints_rad'];samples.append(q)
    save(a.output/'joint-zero-readback.json',dict(arm=arm,target_joints_rad=manifest['goal_joints_rad'],samples=samples))
    require_zero(q,'SAVED_JOINT_ZERO_ARRIVAL_UNCONFIRMED')
   result.update(target_joints_rad=manifest['goal_joints_rad'],actual_joints_rad=samples[-1],
                 motion_sent=not manifest.get('joint_zero_already_at_target'))
  if not manifest.get('joint_zero_already_at_target'):p.invalidate_scene('MANUAL_ARRIVAL')
  save(a.output/'result.json',result);return
 v2=None
 transit='a0_transit' in body
 if transit and (mode!='JAKA_MOVEL' or arm!='right' or any(k in body for k in ('jog','joint_preset','sequence_body_poses','saved_pose_speed_profile'))):
  raise ValueError('A0_TRANSIT_REQUEST_INVALID')
 if body.get('saved_pose_speed_profile')=='WIDE_V1' and ('jog' in body or 'joint_preset' in body):
  raise ValueError('MANUAL_WIDE_SPEED_REQUIRES_SAVED_POSE')
 if 'jog' in body:
  from ares_r.motion.manual_jog import resolve
  body=resolve(body,before['arms'][arm]['T_body_tcp'])
 u_return='u_return_preset' in body
 if u_return:
  import u_lower_center as u
  u.validate(body)
 joint_zero='joint_preset' in body
 if joint_zero:
  from ares_r.motion.saved_joint_zero import validate_request
  q=validate_request(ROOT,body)
  limits=p.model.limits;margin=float(limits.get('soft_limit_margin_rad',0))
  if np.any(np.asarray(q)<np.asarray(limits['lower_rad'])+margin) or np.any(np.asarray(q)>np.asarray(limits['upper_rad'])-margin):
   raise RuntimeError('SAVED_JOINT_ZERO_OUTSIDE_SITE_LIMITS')
  T_body=p.model.tcp(arm,q);mount=p.world['arms'][arm]
  T=np.linalg.inv(transform_xyz_rpy(mount['base_xyz_m'],mount['base_rpy_rad']))@T_body
  pose=T_body[:3,3].tolist()+Rotation.from_matrix(T_body[:3,:3]).as_euler('xyz').tolist()
  base_pose=(T[:3,3]*1000).tolist()+Rotation.from_matrix(T[:3,:3]).as_euler('xyz').tolist()
  actual=before['arms'][arm];ip='192.168.99.100' if arm=='left' else '192.168.99.101'
  files={};context=None;wide=False;path=None;t=time.monotonic()
 else:
  target=manual_pose_payload(body,p.world);pose=target['goal_pose_body_m_rad'];b=p.world['arms'][arm];T=np.linalg.inv(transform_xyz_rpy(b['base_xyz_m'],b['base_rpy_rad']))@transform_xyz_rpy(pose[:3],pose[3:]);base_pose=(T[:3,3]*1000).tolist()+Rotation.from_matrix(T[:3,:3]).as_euler('xyz').tolist()
  actual=before['arms'][arm];motion='MoveL' if mode=='JAKA_MOVEL' else 'MoveJ';speed=float(body.get('linear_speed_mm_s',20) if motion=='MoveL' else body.get('joint_speed_rad_s',.2));acc=100 if motion=='MoveL' else .2
  ip='192.168.99.100' if arm=='left' else '192.168.99.101'
  wide=body.get('saved_pose_speed_profile')=='WIDE_V1'
  if wide:
   from ares_r.motion.saved_pose_controls import WIDE_NATIVE_BINARY
   from ares_r.motion.saved_pose_tcp import verify_wide_target
   from ares_r.motion.tcp_profile import PROFILE_PATH
   profile_hash=sha(ROOT/PROFILE_PATH)
   verify_wide_target(ROOT,body,actual,ip)
   if sha(ROOT/PROFILE_PATH)!=profile_hash:raise RuntimeError('SAVED_TCP_CHANGED_REPREPARE')
   binary=ROOT/'native'/WIDE_NATIVE_BINARY
  from ares_r.motion.block_speed import direct, native_binary, approach_session
  v2=direct(ROOT,body)
  suffix=''
  if v2 and mode!='CUROBO_SERVOJ':
   row=v2['settings']
   acc=row['mm_s2' if motion=='MoveL' else 'joint_rad_s2']
   if not transit:
    suffix=' '+str(row['rad_s'])+' '+str(row['rad_s2'])
    if not v2['session']:binary=native_binary(ROOT,'jaka_direct_speed_v2')
  def input_text(q):return ' '.join(map(str,actual['joints_rad']+[actual['tool_id']]+actual['tool_mm_rad']+base_pose))+f' {motion} {speed} {acc} '+' '.join(map(str,q))+suffix+'\n'
  path=a.output/'controller-input.txt'
  if u_return:
   t=time.monotonic();audit=u.verify(ROOT,before,p.stop)
   q=u.Q.copy()
   path.write_text(input_text(q))
   files={str(f):sha(f) for f in (path,binary,Path(__file__),Path(u.__file__),ROOT/'ros/current/robot-runtime/backend/u14_path.py')}
   context=None
  elif transit:
   from ares_r.motion.a0_transit import PROFILE, prepare, speed_for
   if not v2:acc=speed_for(body['a0_transit']).linear_acceleration_mm_s2
   t=time.monotonic();q,files=prepare(ROOT,body,actual,path,a.output,p,input_text,v2);context=None
  elif v2 and v2['session']:
   path.write_text(input_text([0]*6))
   t=time.monotonic();q=approach_session(ROOT,a.output,p,v2['ref'],path,False)
   path.write_text(input_text(q));files={str(path):sha(path)};context=None
  else:
   path.write_text(input_text([0]*6))
   t=time.monotonic();probe=subprocess.run([str(binary),'prepare',ip,str(path),str(p.stop)],capture_output=True,text=True,timeout=20)
   if probe.returncode:raise RuntimeError('CONTROLLER_IK_FAILED: '+probe.stdout+probe.stderr)
   q=json.loads(probe.stdout.splitlines()[-1])['goal_joints_rad'];path.write_text(input_text(q));files={str(path):sha(path),str(binary):sha(binary)};context=None
 already_zero=False
 if joint_zero:
  from ares_r.motion.saved_joint_zero import ARRIVAL_TOLERANCE_RAD
  already_zero=bool(np.max(np.abs(np.asarray(actual['joints_rad'])))<=ARRIVAL_TOLERANCE_RAD)
 if mode=='CUROBO_SERVOJ' and not already_zero:
  scene=p.scan(before);goal=dict(arm=arm,joints_rad=q,T_body_tcp=transform_xyz_rpy(pose[:3],pose[3:]).tolist(),tool_id=actual['tool_id']);plans={arm:p.plan(arm,before,scene,goal)};inactive='left' if arm=='right' else 'right';other=p.observation['arms'][inactive]
  site=json.loads((ROOT/'config/jaka_mini2_motion.site.json').read_text());text,audit=package_native_preview([other['joints_rad']]*5,.08,site,tool_id=other['tool_id'],controller_tool_pose_mm_rad=other['tool_mm_rad'],captured_at_unix=p.observation['captured_at_unix'],speed_ceiling_rad_s=p.velocity,accel_ceiling_rad_s2=p.acceleration,tracking_stop_threshold_deg=1.5)
  lines=text.splitlines();plans[inactive]=dict(arm=inactive,points=[other['joints_rad']]*5,header_lines=lines[:4],scene_snapshot_id=scene[inactive]['scene_snapshot_id'],hard_validity={'hard_valid':True})
  p.validate_pair(plans,scene,before);context=p.capture_execution_context();context['rows']={k:v.tolist() for k,v in context['rows'].items()}
  if joint_zero:
   from ares_r.motion.saved_joint_zero import require_zero
   require_zero(context['rows'][arm][-1],'SAVED_JOINT_ZERO_PLAN_ENDPOINT_MISMATCH')
  for side in ('left','right'):f=p.phase_dir/(side+'-native.txt');files[str(f)]=sha(f)
  files[str(p.binary)]=sha(p.binary)
 binding=body.get('saved_pose_binding')
 if binding:
  source=ROOT/binding['source']
  if sha(source)!=binding['source_sha256']:raise ValueError('SAVED_POSE_CHANGED_REPREPARE')
  files[str(source)]=binding['source_sha256']
 files.update(p.file_binding)
 epoch=ROOT/'worklog/runtime/manual-control-epoch'
 control_epoch=epoch.read_text() if epoch.exists() else ''
 manifest=dict(control_epoch=control_epoch,native_velocity_rad_s=p.velocity,native_acceleration_rad_s2=p.acceleration,body_local_slam_diagnostic=body.get('base_monitor_mode')=='BODY_LOCAL_SLAM_DIAGNOSTIC',arm=arm,control_mode=mode,files=files,observation=p.observation if context else before,context=context,controller_ip=ip,native_input=str(path) if path is not None else None,expires_at_unix=time.time()+300,target_body_m_rad=pose,target_arm_base_mm_rad=base_pose,goal_joints_rad=q)
 if u_return:
  manifest.update(u_return=audit,expires_at_unix=time.time()+60)
 if v2:
  manifest['speed_binding']=v2
  files.update(v2['files'])
 if joint_zero:
  manifest.update(joint_preset=body['joint_preset'],joint_zero_already_at_target=already_zero)
 if transit:
  manifest['a0_transit']=dict(stage=body['a0_transit'],run_id=body['a0_run_id'],revision=PROFILE.revision)
 if wide:
  from ares_r.motion.tcp_profile import PROFILE_PATH
  manifest['saved_pose_speed_profile']='WIDE_V1'
  manifest['saved_pose_id']=binding['pose_id']
  manifest['files'][str(ROOT/PROFILE_PATH)]=profile_hash
 if 'jog' in body:manifest['jog']=body['jog'];manifest['expires_at_unix']=time.time()+30
 if 'sequence_body_poses' in body:
  from ares_r.motion.manual_pose_sequence import bind_sequence
  bind_sequence(manifest,body,ROOT)
 result=dict(success=True,prepared=True,arm=arm,control_mode=mode,manifest=manifest,manifest_hash=digest(manifest),elapsed_s=time.monotonic()-t,preview_kind=u.KIND if u_return else 'JOINT_ZERO_ALREADY_AT_TARGET' if already_zero else 'CUROBO_FULL_TRAJECTORY' if context else 'CONTROLLER_IK_ONLY_NO_POINTCLOUD_COLLISION_CHECK')
 save(a.output/'prepared.json',result);print(json.dumps({k:v for k,v in result.items() if k!='manifest'}),flush=True)
if __name__=='__main__':main()
