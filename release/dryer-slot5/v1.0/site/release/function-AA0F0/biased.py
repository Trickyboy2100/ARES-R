"""AA0F0-B task variant; reuse existing preparation and native HOLD executor."""
import argparse,hashlib,json,os
from pathlib import Path
import sys,time

DEMO='right_arm_tray_fetch_hold_biased_v1'
_SELECTED_VERSION=None
_SELECTED_CAPABILITY='AA0F0-B'
def load(p):return json.loads(Path(p).read_text())
def verify(site,version=None,capability=None):
    capability=capability or _SELECTED_CAPABILITY
    folder=site/'demos'/DEMO
    if (site/'demos/capability_versions'/(capability+'.json')).exists():
        from ares_r.demos.capability_versions import resolve_version
        folder=Path(resolve_version(site,capability,version or _SELECTED_VERSION)['profile_dir'])
    elif capability!='AA0F0-B':
        raise ValueError('AA0F0_PROFILE_MISSING')
    c=load(folder/'calibration.json');p=folder/'parameters.json'
    if c['scope']!='AA0F0-B_ONLY' or hashlib.sha256(p.read_bytes()).hexdigest()!=c['parameters_sha256']:raise ValueError('BIASED_PROFILE_CHANGED')
    return c,load(p)
def check_high_start(site, telemetry):
    import numpy as np
    from scipy.spatial.transform import Rotation
    def find(value):
        if isinstance(value,dict):
            if 'right/front_right_high_axes_aligned' in value:return value['right/front_right_high_axes_aligned']
            for item in value.values():
                result=find(item)
                if result:return result
        elif isinstance(value,list):
            for item in value:
                result=find(item)
                if result:return result
    pose=find(load(site/'config/arm_pose_registry.json'))
    if not pose or telemetry.get('errors'):raise ValueError('B_HIGH_START_FEEDBACK_REQUIRED')
    actual=np.asarray(telemetry['arms']['right']['T_body_tcp']);expected=np.asarray(pose['T_body_tcp'])
    gap=float(np.linalg.norm(actual[:3,3]-expected[:3,3]))
    angle=float(np.degrees(Rotation.from_matrix(expected[:3,:3].T@actual[:3,:3]).magnitude()))
    if gap>.01 or angle>3:raise ValueError('B_FRESH_START_REQUIRES_RIGHT_FRONT_HIGH: position_mm=%.3f angle_deg=%.3f'%(gap*1000,angle))
    return dict(passed=True,position_error_m=gap,rotation_error_deg=angle,source='right/front_right_high_axes_aligned')

def bind_biased_preflight(runner, site, approved):
    """Keep original tool/site gates; replace zero-only policy with exact B binding."""
    import ast
    source=(site/'scripts/run_pick_reset_timing.py').read_text()
    node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='preflight')
    function='\n'.join(source.splitlines()[node.lineno-1:node.end_lineno])
    old="bias=zero_tcp_bias(params);"
    if function.count(old)!=1:raise ValueError('BIASED_PREFLIGHT_BOUNDARY_CHANGED')
    function=function.replace(old,"bias=validate_biased_parameters(params);")
    function=function.replace('NONZERO_TASK_TCP_OFFSET','BIASED_TASK_PARAMETERS_MISMATCH').replace('zero-bias.json','biased-task-binding.json')
    function=function.replace("zero_tcp_bias=bias['passed']", "zero_tcp_bias=False,task_bias_bound=bias['passed']")
    runner.validate_biased_parameters=lambda params:dict(passed=params==approved and verify(site)[1]==approved,
        policy='AA0F0_B_EXACT_PROFILE_BINDING',task_tcp_offset_m_rad=params.get('task_tcp_offset_m_rad'),
        calibration=verify(site)[0],zero_task_bias_required=False)
    exec(compile(function,'AA0F0_B_VERSIONED_PREFLIGHT','exec'),runner.__dict__)

def main():
    global _SELECTED_VERSION,_SELECTED_CAPABILITY
    a=argparse.ArgumentParser();a.add_argument('--version',default=None);a.add_argument('--capability',choices=('AA0F0-B','AA0F0'),default='AA0F0-B');a.add_argument('stage',choices=['bind','execute']);a.add_argument('--prepared',type=Path,required=True);a.add_argument('--site',type=Path,required=True);x=a.parse_args();_SELECTED_VERSION=x.version;_SELECTED_CAPABILITY=x.capability;site=x.site.resolve();prepared=x.prepared.resolve()
    if site/'worklog/evidence' not in prepared.parents:raise ValueError('PRIVATE_RUN_REQUIRED')
    if not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN'):raise PermissionError('CANONICAL_OWNER_REQUIRED')
    c,p=verify(site);sys.path[:0]=[str(site/'src'),str(site/'scripts'),str(site.parent/'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks')]
    from blocks.live_payload import read_tool,prepared_binding
    if read_tool(site)['tool_revision']!=c['tool_revision']:raise ValueError('CALIBRATION_TOOL_CHANGED')
    req=load(prepared/'pregrasp/planner_request.json')
    applied=load(prepared/'applied-offset.json')
    if (applied['scope']!='AA0F0-B_ONLY' or applied['base_offset_m_rad']!=p['task_tcp_offset_m_rad'] or applied['additional_tcp_local_z_deg']!=p.get('additional_tcp_local_z_deg',0) or req.get('task_tcp_offset_m_rad')!=applied['effective_offset_m_rad']):raise ValueError('BIASED_GOAL_NOT_BOUND')
    manifest_path=prepared/'native-manifest.json';m=load(manifest_path)
    if x.stage=='bind':
        if (prepared/'biased-binding.json').exists():raise ValueError('ALREADY_BOUND')
        (prepared/'native-manifest.original.json').write_text(json.dumps(m,indent=2)+'\n')
        # Only task-goal metadata differs; sender and physical timing stay equal.
        for k in ['contact_sender','motion_speed_profile','lift_velocity_rad_s','contact_velocity_rad_s','tracking_stop_deg']:
            if m['parameters'].get(k)!=p.get(k):raise ValueError('UNEXPECTED_DYNAMICS_CHANGE:'+k)
        m['parameters']=p;m['grasp_calibration']=c
        manifest_path.write_text(json.dumps(m,indent=2)+'\n')
        binding=dict(calibration=c,manifest_sha256=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),request_sha256=hashlib.sha256((prepared/'pregrasp/planner_request.json').read_bytes()).hexdigest())
        (prepared/'biased-binding.json').write_text(json.dumps(binding,indent=2)+'\n');return
    binding=load(prepared/'biased-binding.json')
    if binding['calibration']!=c or hashlib.sha256(manifest_path.read_bytes()).hexdigest()!=binding['manifest_sha256']:raise ValueError('BIASED_BINDING_CHANGED')
    if hashlib.sha256((prepared/'pregrasp/planner_request.json').read_bytes()).hexdigest()!=binding['request_sha256']:raise ValueError('BIASED_REQUEST_CHANGED')
    from blocks.runner import PayloadSessions
    from version_policy import load_runner,verify_result
    from blocks.canonical import verify_pick_result
    sessions=PayloadSessions(site/'worklog/runtime/ros-business-payloads.sqlite');sid=None
    try:
        if sessions.active():raise ValueError('EXISTING_PAYLOAD_OR_RECOVERY_REQUIRED')
        tool=read_tool(site);payload=prepared_binding(site,prepared,tool)
        runner=load_runner(site,p);bind_biased_preflight(runner,site,p)
        from base_monitor import BaseMonitor
        import ares_r.manipulation.pick_reset_pipeline as shared_pipeline
        shared_pipeline.StationaryBaseMonitor=BaseMonitor
        sid=sessions.create('tray',payload['tool_revision'],payload['geometry_revision'],{'binding':payload,'calibration':c},state='PICK_IN_PROGRESS')
        out=prepared/'hold-execution';sys.argv=['AA0F0-B','--prepared',str(prepared),'--output',str(out),'--authorization',runner.HOLD_AUTH,'--hold-after-lift','--onsite-observer-confirmed']
        runner.main();result=verify_result(out,p)
        if read_tool(site)['tool_revision']!=c['tool_revision']:raise ValueError('TOOL_CHANGED_DURING_PICK')
        result['proof']['binding']=payload;result['proof']['calibration']=c;result['success']=True;sessions.confirm_pick(sid,result['proof']);result['payload_session_id']=sid
        (out/'block_result.json').write_text(json.dumps(result,indent=2)+'\n')
    except BaseException:
        if sid and sessions.get(sid)['state']=='PICK_IN_PROGRESS':sessions.transition(sid,'PICK_IN_PROGRESS','UNCERTAIN')
        raise
    finally:sessions.close()
if __name__=='__main__':main()
