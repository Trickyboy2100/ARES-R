"""Explicit V1.1 post-lift policy; native/tool/arrival validation retained."""
import ast,hashlib,json,subprocess,tempfile
from pathlib import Path

POST_CALL="measured('VERIFY_AFTER_LIFT_PARALLEL',verify_after_lift)"
def remove_post_lift_verification(source, version='1.1'):
 if source.count(POST_CALL)!=1:raise ValueError('POST_LIFT_POLICY_BOUNDARY_CHANGED')
 return source.replace(POST_CALL,"measured('POST_LIFT_VERIFICATION_SKIPPED',lambda:dict(state='SKIPPED_BY_VERSION',version=%r))" % version)

def skip_repeat_target_confirmation(source):
 """Remove only the pre-dispatch Epic re-detection, not initial observation."""
 tree=ast.parse(source);main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
 candidates=[]
 for node in ast.walk(main):
  if not isinstance(node,ast.Try):continue
  first=next((i for i,n in enumerate(node.body) if isinstance(n,ast.ImportFrom) and n.module=='ares_r.adapters.epic'),None)
  last=next((i for i,n in enumerate(node.body) if isinstance(n,ast.If) and 'fresh ID1 target changed; reprepare before motion' in ast.get_source_segment(source,n)),None)
  if first is not None and last is not None and first<last:candidates.append((node.body[first],node.body[last]))
 if len(candidates)!=1 or source.count('pick-reset-start-confirmation')!=1:raise ValueError('TARGET_CONFIRMATION_POLICY_BOUNDARY_CHANGED')
 start,end=candidates[0];lines=source.splitlines(keepends=True);indent=' '*start.col_offset
 replacement=indent+"import numpy as np\n"+indent+"measured('TARGET_CONFIRMATION_SKIPPED',lambda:skip_target_confirmation(out,live,request))\n"
 return ''.join(lines[:start.lineno-1])+replacement+''.join(lines[end.end_lineno:])

def skip_target_confirmation(output,live,request,version='1.3'):
 observation=json.loads((live.epoch/'manipulation_observation.json').read_text())
 if not request.get('observation_id') or request['observation_id']!=observation.get('observation_id'):
  raise ValueError('INITIAL_OBSERVATION_BINDING_CHANGED')
 proof=dict(state='SKIPPED_BY_VERSION',version=version,detection_calls=0,
   reason='USE_INITIAL_FRESH_OBSERVATION_BOUND_PLAN',observation_id=observation['observation_id'],
   scene_snapshot_id=request['scene_snapshot_id'])
 (output/'target-confirmation.json').write_text(json.dumps(proof,indent=2)+'\n')
 return proof

def persist_fault_before_stop(source):
 old="live.stop();state.update(state='FAULT',error=str(exc),elapsed_s=time.monotonic()-start);save(out/'status.json',state);raise"
 if source.count(old)!=1:raise ValueError('EXECUTION_FAULT_POLICY_BOUNDARY_CHANGED')
 indent=source[:source.index(old)].rsplit('\n',1)[-1]
 if indent.strip():raise ValueError('EXECUTION_FAULT_INDENTATION_CHANGED')
 replacement="state.update(state='FAULT',error=str(exc),elapsed_s=time.monotonic()-start)\n"
 replacement+=indent+"try:\n"
 replacement+=indent+"    print(json.dumps(dict(error=str(exc),stage=state.get('stage'))),flush=True)\n"
 replacement+=indent+"    save(out/'status.json',state)\n"
 replacement+=indent+"    save(out/'execution-failure.json',dict(error=str(exc),stage=state.get('stage'),at_unix=time.time()))\n"
 replacement+=indent+"finally:\n"+indent+"    live.stop()\n"+indent+"raise"
 return source.replace(old,replacement)

def record_arrival_checks(source,timeout_s=8.):
 old_import='from ares_r.motion.arrival_contract import await_arrival'
 old_call='result=await_arrival(sample,target,event=lambda phase:event(stage,phase,{}))'
 if source.count(old_import)!=1 or source.count(old_call)!=1:raise ValueError('ARRIVAL_RECORDING_BOUNDARY_CHANGED')
 if not 2.<=float(timeout_s)<=15.:raise ValueError('ARRIVAL_READBACK_TIMEOUT_OUT_OF_RANGE')
 return source.replace(old_import,'from arrival_policy import await_arrival_recorded as await_arrival').replace(old_call,
   "result=await_arrival(sample,target,event=lambda phase:event(stage,phase,{}),timeout_s=%r,evidence_path=live.out/(stage+'.arrival-check.json'))" % float(timeout_s))

def guard_contact_native_start(source):
 anchor="        step('scene_invalidate',lambda:live.invalidate('PICK_RESET_'+name))"
 lines=source.splitlines(keepends=True)
 send=[line for line in lines if line.startswith("        step('native_send',") or line.strip()=="send(file,log)"]
 if source.count(anchor)!=1 or len(send)!=1:
  raise ValueError('CONTACT_NATIVE_START_POLICY_BOUNDARY_CHANGED')
 source=source.replace(anchor,"        from arrival_policy import await_contact_native_start, run_contact_native_send\n"
   +anchor+"\n"
   "        if name=='contact':\n"
   "            step('native_start_settle',lambda:await_contact_native_start(live,params['contact_sender'],file,out/'contact.native-start.json'))")
 original=send[0].strip()
 return source.replace(send[0],"        if name=='contact':\n"
   "            run_contact_native_send(lambda:"+original+",log,file)\n"
   "        else:\n            "+original+"\n")

def execution_policy_version(params):
 """Performance-only V1.5 inherits every V1.4 execution guard."""
 version=params.get('capability_version')
 if version=='1.5':
  if params.get('performance_profile')!='V15_MATCHED_PREWARM_PARALLEL_READONLY_STATE':
   raise ValueError('UNKNOWN_PERFORMANCE_EXECUTION_POLICY')
  return '1.4'
 return version

def load_runner(site,params):
 execution_version=execution_policy_version(params)
 from blocks.tray_hold import load_tray_hold
 runner=load_tray_hold(site)
 if params.get('post_lift_verification_enabled',True):return runner
 library=site.parent/'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks'
 manifest=json.loads((library/'patches/tray_hold_manifest.json').read_text())
 with tempfile.TemporaryDirectory(prefix='aa-b-v11-') as folder:
  p=Path(folder)/'scripts/run_pick_reset_timing.py';p.parent.mkdir();p.write_bytes((site/'scripts/run_pick_reset_timing.py').read_bytes())
  subprocess.run(['patch','--batch','-p1'],cwd=folder,input=(library/'patches/tray_hold.patch').read_bytes(),capture_output=True,check=True)
  if hashlib.sha256(p.read_bytes()).hexdigest()!=manifest['result_sha256']:raise ValueError('VERSION_RUNNER_HASH_CHANGED')
  source=remove_post_lift_verification(p.read_text(),params.get('capability_version','1.1'))
  if params.get('repeat_target_confirmation_enabled',True) is False:
   if execution_version not in ('1.3','1.4'):raise ValueError('REPEAT_TARGET_POLICY_VERSION_REQUIRED')
   source=record_arrival_checks(persist_fault_before_stop(skip_repeat_target_confirmation(source)),params.get('arrival_readback_timeout_s',8.))
   runner.skip_target_confirmation=lambda out,live,request: skip_target_confirmation(
       out,live,request,version=params['capability_version'])
  if execution_version=='1.4':
   source=guard_contact_native_start(source)
  exec(compile(source,str(p),'exec'),runner.__dict__)
 if execution_version=='1.4':
  from prearm_recovery import install_prearm_recovery
  install_prearm_recovery(runner)
 runner.ROOT=site
 return runner

def verify_result(output,params):
 import blocks.canonical as canonical
 if params.get('post_lift_verification_enabled',True):return canonical.verify_pick_result(output,expected_result='TRAY_PICK_LIFT230_HOLD')
 source=Path(canonical.__file__).read_text();node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='verify_pick_result')
 function='\n'.join(source.splitlines()[node.lineno-1:node.end_lineno])
 old='proof=json.loads((out/\'post-lift-verification.json\').read_text())'
 if function.count(old)!=1:raise ValueError('RESULT_POLICY_BOUNDARY_CHANGED')
 function=function.replace(old,"proof={'verification':{'result':'SKIPPED_BY_VERSION','phase':'POST_LIFT'},'pre_lift':next((r.get('result',{}) for r in result.get('stages',[]) if r.get('stage')=='VERIFY_BEFORE_LIFT'),{})}")
 function=function.replace("proof.get('verification',{}).get('result')=='PASS'","proof['pre_lift'].get('verification',{}).get('result')=='PASS'")
 namespace=dict(canonical.__dict__);exec(compile(function,'V11_RESULT_POLICY','exec'),namespace)
 result=namespace['verify_pick_result'](output,expected_result='TRAY_PICK_LIFT230_HOLD')
 result.update(post_lift_verification_performed=False,verification_policy='PRE_LIFT_GRASP_PLUS_NATIVE_ARRIVAL')
 return result
