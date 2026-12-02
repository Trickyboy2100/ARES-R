"""Prepare both segments before dispatch; no solve or scan at center."""
import time
from concurrent.futures import ThreadPoolExecutor
from .core import validate_pair,require_provider,digest,ARMS

def fixed_sequence(p,targets,execute=False):
 result=dict(success=False,terminal_state='PREPARING',return_to_saved_pose_verified=False,segments={},legs={})
 dispatched=False
 try:
  validate_pair(targets);require_provider(p)
  observation=p.observe_both();scene=p.scan(observation);centers=p.centers()
  with ThreadPoolExecutor(max_workers=2) as pool:
   fs={a:pool.submit(p.plan,a,observation,scene,centers[a]) for a in ARMS}
   plans={a:f.result() for a,f in fs.items()}
  proof=p.validate_pair(plans,scene,observation)
  if proof.get('passed') is not True:raise RuntimeError('PAIR_PATH_VALIDATION_FAILED')
  first=p.capture_execution_context()
  fixed=p.prepare_fixed_restore(scene,targets)
  # All expensive preparation is now complete, before either arm moves.
  for name,context,goals in [('center',first,centers),('restore',fixed,targets)]:
   p.activate_execution_context(context)
   row=dict(plans=context['plans'],pair_validation=context['proof'],binding=digest(context['proof']),arrival={})
   result['segments'][name]=row;result['legs']['center_leg' if name=='center' else 'restore_leg']=row
   if execute:
    if name=='restore':p.center_dwell(.5)
    p.check_cancelled();dispatched=True;p.execute_pair(context['plans'],row['binding'])
    row['arrival']=p.verify_both(goals)
    if not all(row['arrival'].get(a,{}).get('passed') is True for a in ARMS):raise RuntimeError('BOTH_ARMS_ARRIVAL_NOT_CONFIRMED')
  p.invalidate_scene('FIXED_DEMO_COMPLETED' if execute else 'FIXED_DEMO_PREPARED')
  result.update(success=True,terminal_state='DUAL_CENTER_RESTORE_COMPLETED' if execute else 'PREPARED_ONLY',return_to_saved_pose_verified=execute)
 except BaseException as e:
  if dispatched:
   try:p.stop_both();p.invalidate_scene('FIXED_DEMO_FAULT')
   except Exception as stop:result['stop_error']=str(stop)
  center=result['segments'].get('center',{}).get('arrival',{})
  result.update(error_code=str(e),terminal_state='CENTER_ARRIVED_RESTORE_FAILED' if all(center.get(a,{}).get('passed') is True for a in ARMS) else 'FAULT')
 return result
