"""AA0P0: scan-yield first, then existing ID9 place/retreat/center implementation."""
import argparse,hashlib,importlib.util,json,math,os,sys,time
from pathlib import Path

def load(p):return json.loads(Path(p).read_text())
def terminal_yaw_level_request(request):
 result=dict(request,orientation='LEVEL_YAW_TARGET',yaw_target_rad=0.0)
 result.pop('explicit_rotation',None)
 return result

def main():
 p=argparse.ArgumentParser();p.add_argument('--site',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();site=a.site.resolve();out=a.output.resolve()
 if not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN'):raise PermissionError('CANONICAL_OWNER_REQUIRED')
 if site/'worklog/evidence' not in out.parents:raise ValueError('EVIDENCE_SCOPE_REQUIRED')
 out.mkdir(parents=True,exist_ok=False)
 sys.path[:0]=[str(site/'src'),str(site/'scripts'),str(site.parent/'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks')]
 from blocks.runner import PayloadSessions
 from blocks.live_payload import read_tool
 from blocks.place_runtime import execute_with_payload
 from ares_r.manipulation.attached_collision import verify_attached_collision
 params=load(site/'demos/right_arm_scale_tray_place_v1/parameters.json')
 spec=importlib.util.spec_from_file_location('existing_scale_place',site/'scripts/run_dmp_place_demo.py');existing=importlib.util.module_from_spec(spec);spec.loader.exec_module(existing);existing.DEMO_ID=params['demo_id']
 sessions=PayloadSessions(site/'worklog/runtime/ros-business-payloads.sqlite');rows=sessions.active()
 if len(rows)!=1:raise ValueError('ONE_HELD_PAYLOAD_REQUIRED')
 sid=rows[0][0];session=sessions.get(sid);evidence=session['evidence'];binding=evidence['binding'];geometry=binding['geometry']
 if session['state']!='HELD_CONFIRMED' or session['object_type']!='tray':raise ValueError('HELD_TRAY_REQUIRED')
 # V1.1 explicitly has no post-lift verification. Its accepted pre-lift proof
 # plus native arrival is retained, never rewritten into a post-lift PASS.
 if evidence.get('verification',{}).get('result')=='SKIPPED_BY_VERSION':
  if evidence.get('pre_lift',{}).get('verification',{}).get('result')!='PASS':raise ValueError('PRE_LIFT_PROOF_REQUIRED')
 elif evidence.get('verification',{}).get('result')!='PASS':raise ValueError('GRASP_PROOF_REQUIRED')
 tool=read_tool(site)
 if tool['tool_revision']!=session['tool_revision']:raise ValueError('TOOL_REVISION_CHANGED')
 verify_attached_collision(geometry,geometry['revision'])
 def save(name,value):existing.save(out/name,value)
 def event(stage,state='START',**detail):
  value=dict(stage=stage,state=state,at_unix=time.time(),detail=detail);print(json.dumps(value,ensure_ascii=False),flush=True);save('status.json',value)
 save('source-payload-binding.json',dict(session_id=sid,tool_revision=tool['tool_revision'],geometry=geometry,source_evidence=evidence,policy='V11_PRE_LIFT_PLUS_NATIVE_ARRIVAL'))
 existing.site_ceiling(params['required_site_max_velocity_rad_s']);state=existing.telemetry();existing.controller_guard(state);existing.tool_guard(state,params['required_tool_id'])
 pose=params['scan_yield_pose'];T=pose['T_body_tcp'];position=[row[3] for row in T[:3]];rotation=[row[:3] for row in T[:3]]
 import numpy as np
 current=existing.tcp_of(state);gap=float(np.linalg.norm(current[:3,3]-position))
 yaw_error=abs(math.atan2(current[1,2],current[0,2]))
 if gap>.003 or yaw_error>math.radians(3):
  d=out/'00-scan-yield';d.mkdir();event('SCAN_YIELD_PLAN');progress=existing.Progress()
  def plan(directory=None):
   request=existing.place_plan_payload(position,'AA0P0_SCAN_YIELD','FORCE_RESCAN',rotation,params['platform'],params['demo_id'],{'ik_samples':25},0.0)
   start=existing.telemetry()['arms']['right']['joints_rad'];q=pose['joints_rad'];near=[s+((t-s+math.pi)%(2*math.pi)-math.pi) for s,t in zip(start,q)];request.update(orientation='LEVEL_YAW_TARGET',yaw_target_rad=0.0,ik_seeds_rad=[near],attached_object_geometry=geometry,attached_object_revision=geometry['revision']);request.pop('explicit_rotation',None);request.pop('hard_level_manifold',None)
   return existing.plan_leg(request,'scan_yield',Path(directory) if directory else d,float(load(site/'config/system.json')['curobo']['timeout_s']),tolerance_deg=params['platform']['level_tolerance_deg'],final_yaw_rad=0.0,rounds=1,progress=progress)
  record=plan();event('SCAN_YIELD_EXECUTE');existing.execute_leg(plan,record,'scan_yield','SCAN_YIELD',d,progress)
 after=existing.telemetry();existing.controller_guard(after);actual=existing.tcp_of(after);err=float(np.linalg.norm(actual[:3,3]-position));save('scan-yield-arrival.json',dict(expected_body_m=position,actual_body_m=actual[:3,3].tolist(),error_m=err,telemetry=after))
 if err>.005 or abs(math.atan2(actual[1,2],actual[0,2]))>math.radians(3):raise ValueError('SCAN_YIELD_NOT_REACHED')
 # Keep roll/pitch level throughout; yaw is allowed to converge to zero.
 # EXPLICIT would incorrectly demand zero yaw already at the first sample.
 original_payload=existing.place_plan_payload
 def level_payload(*args,**kwargs):
  return terminal_yaw_level_request(original_payload(*args,**kwargs))
 existing.place_plan_payload=level_payload
 original_detect=existing.detect_place_target
 def detect_fresh_with_bounded_retry(parameters,directory):
  for attempt in range(1,4):
   try:return original_detect(parameters,directory)
   except SystemExit as error:
    f=Path(directory)/'detection.json'
    if f.exists():
     record=load(f);existing.save(Path(directory)/('detection-attempt%d.json'%attempt),record)
    else:raise
    if record.get('raw_response')!='000,3020' or attempt==3:raise
    event('ID9_RETRY',attempt=attempt,reason='3020; new capture; no old pose reused')
    time.sleep(.5)
 existing.detect_place_target=detect_fresh_with_bounded_retry
 event('ID9_PLACE_BEGIN')
 def validate():
  live=sessions.get(sid);actual=read_tool(site)
  if live['state']!='HELD_CONFIRMED' or actual['tool_revision']!=tool['tool_revision']:raise ValueError('PAYLOAD_OR_TOOL_CHANGED')
  return dict(validated=True,geometry=geometry,tool_revision=actual['tool_revision'],policy='SOURCE_V11_NATIVE_ARRIVAL_AND_OPERATOR_HOLD_CONFIRMATION')
 dispatched=[False]
 original_execute_plan=existing.execute_plan
 def tracked_execute_plan(*args,**kwargs):
  dispatched[0]=True
  return original_execute_plan(*args,**kwargs)
 existing.execute_plan=tracked_execute_plan
 try:
  result=execute_with_payload(existing,params,out/'place-execution',sessions,sid,validate_payload=validate,return_center=True)
  save('result.json',result);event('RELEASED_RETREATED_CENTER','SUCCEEDED')
 except BaseException as error:
  # A failed camera/plan before any dispatch cannot change the prior physical
  # hold. Preserve an explicit proof instead of losing a valid input session.
  if not dispatched[0] and sessions.get(sid)['state']=='UNCERTAIN':
   save('no-dispatch-held-retained.json',dict(previous_state='HELD_CONFIRMED',session_id=sid,dispatch_attempted=False,error=str(error),policy='READONLY_PREPARATION_CANNOT_RELEASE_PAYLOAD'))
   sessions.transition(sid,'UNCERTAIN','HELD_CONFIRMED')
  raise
 finally:sessions.close()
if __name__=='__main__':main()
