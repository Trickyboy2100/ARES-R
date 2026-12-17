"""Canonical-owned manual motion entrypoints; shared physical ownership and stop."""
import json,os,subprocess,sys,time,uuid
from pathlib import Path
from .manual_pose import manual_pose_payload

def rootdir(backend):return Path(backend.root)/'worklog/evidence/manual-pose'
def prepare(backend,body):
 backend.roundtrip.check_physical_access(body)
 if backend._console().active():raise RuntimeError('DEMO_ACTIVE_STOP_FIRST')
 if body.get('control_mode') not in ('JAKA_MOVEJ','JAKA_MOVEL','CUROBO_SERVOJ'):raise ValueError('CONTROL_MODE_REQUIRED')
 manual_pose_payload(body,json.loads((Path(backend.root)/'config/robot_world.json').read_text()))
 plan_id=uuid.uuid4().hex;out=rootdir(backend)/plan_id;out.mkdir(parents=True);(out/'input.json').write_text(json.dumps(body))
 backend.physical_status()
 with backend._physical_guard:
  if backend._base_running or backend._physical_process is not None:raise RuntimeError('PHYSICAL_OWNER_ACTIVE')
  abort=out/'stop.request';log=out/'prepare.log'
  f=log.open('x')
  try:
   proc=subprocess.Popen([sys.executable,str(Path(backend.root)/'scripts/run_manual_pose.py'),'--input',str(out/'input.json'),'--output',str(out/'prepare')],cwd=backend.root,env=dict(os.environ,PYTHONPATH=str(Path(backend.root)/'src'),ARES_R_ABORT_FILE=str(abort)),stdout=f,stderr=subprocess.STDOUT)
  except BaseException:f.close();raise
  backend._physical_process=proc;backend._physical_abort_path=abort;backend._physical_state={'state':'RUNNING','mode':'MANUAL_PREPARATION','plan_id':plan_id,'log':str(log)}
 try:
  rc=proc.wait(timeout=240)
  if rc:raise RuntimeError('MANUAL_PREPARE_FAILED: '+log.read_text()[-1000:])
 except BaseException:
  if proc.poll() is None:proc.terminate();proc.wait(timeout=15)
  raise
 finally:
  f.close()
  with backend._physical_guard:
   if backend._physical_process is proc:backend._physical_process=None;backend._physical_state={'state':'IDLE'}
 data=json.loads((out/'prepare/prepared.json').read_text());return dict(plan_id=plan_id,manifest_hash=data['manifest_hash'],arm=data['arm'],control_mode=data['control_mode'],target_body_m_rad=data['manifest']['target_body_m_rad'],target_arm_base_mm_rad=data['manifest']['target_arm_base_mm_rad'],goal_joints_rad=data['manifest']['goal_joints_rad'],preview_kind=data['preview_kind'],elapsed_s=data['elapsed_s'],execution_package_ready=True)

def execute(backend,body):
 backend.roundtrip.check_physical_access(body)
 if backend._console().active():raise RuntimeError('DEMO_ACTIVE_STOP_FIRST')
 if body.get('authorization')!='EXECUTE MANUAL POSE' or body.get('onsite_observer_confirmed') is not True:raise PermissionError('MANUAL_EXECUTION_CONFIRMATION_REQUIRED')
 pid=body['plan_id']
 if not isinstance(pid,str) or len(pid)!=32 or any(c not in '0123456789abcdef' for c in pid):raise ValueError('INVALID_PLAN_ID')
 out=rootdir(backend)/pid;path=out/'prepare/prepared.json';data=json.loads(path.read_text())
 if body.get('manifest_hash')!=data['manifest_hash']:raise ValueError('PREVIEW_HASH_MISMATCH')
 if time.time()>data['manifest']['expires_at_unix']:raise ValueError('PLAN_EXPIRED_REPREPARE')
 backend.physical_status()
 with backend._physical_guard:
  if backend._base_running or backend._physical_process is not None:raise RuntimeError('PHYSICAL_OWNER_ACTIVE')
  consumed=out/'consumed';fd=os.open(consumed,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(fd)
  abort=out/'stop.request';log=out/'execute.log';stream=log.open('x')
  try:proc=subprocess.Popen([sys.executable,str(Path(backend.root)/'scripts/run_manual_pose.py'),'--input',str(path),'--output',str(out/'execute'),'--execute'],cwd=backend.root,env=dict(os.environ,PYTHONPATH=str(Path(backend.root)/'src'),ARES_R_ABORT_FILE=str(abort)),stdout=stream,stderr=subprocess.STDOUT)
  except BaseException:stream.close();raise
  backend._physical_process=proc;backend._physical_stream=stream;backend._physical_abort_path=abort;backend._physical_state={'state':'RUNNING','mode':'MANUAL_POSE','started_at_unix':time.time(),'plan_id':pid,'arm':data['arm'],'control_mode':data['control_mode'],'log':str(log),'output':str(out/'execute')}
 return dict(started=True,plan_id=pid,arm=data['arm'],control_mode=data['control_mode'])
