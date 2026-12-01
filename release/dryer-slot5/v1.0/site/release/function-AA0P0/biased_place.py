"""AA0P0 V1.1 composition, preserving the proven V1.0 entrypoint."""
import argparse,copy,hashlib,importlib.util,json,os,sys,time
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation

def load(p):return json.loads(Path(p).read_text())
def file_sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def apply_orientation_bias(rotation,bias):
    return Rotation.from_euler('xyz',bias['task_tcp_offset_m_rad'][3:]).as_matrix()@np.asarray(rotation)@Rotation.from_euler('z',bias.get('additional_tcp_local_z_deg',0),degrees=True).as_matrix()
def apply_pose_bias(target,bias):
    T=np.asarray(target,float).copy();T[:3,3]+=np.asarray(bias['task_tcp_offset_m_rad'][:3]);T[:3,:3]=apply_orientation_bias(T[:3,:3],bias);return T

def load_profile(site,overrides=None,version='1.1'):
    from ares_r.demos.capability_versions import resolve_version
    row=resolve_version(site,'AA0P0',version);directory=Path(row['profile_dir']);params=load(directory/'parameters.json')
    if version in ('1.2','1.3'):
        calibration=load(directory/'calibration.json')
        if params['task_tcp_offset_m_rad']!=[0.0]*6 or params['additional_tcp_local_z_deg']!=0.0:
            raise ValueError('AA0P0_V12_EXPECTS_ZERO_TASK_BIAS')
    else:
        source=params['task_bias_source'];folder=site/'demos/right_arm_tray_fetch_hold_biased_v1/versions/1.1'
        if file_sha(folder/'parameters.json')!=source['parameters_sha256'] or file_sha(folder/'calibration.json')!=source['calibration_sha256']:raise ValueError('SOURCE_PICK_CALIBRATION_CHANGED')
        calibration=load(folder/'calibration.json')
    # V1.1 uses zero task offsets; the source calibration remains tool-bound.
    bias=dict(task_tcp_offset_m_rad=[0.0]*6,additional_tcp_local_z_deg=0.0)
    for stage,mode in (overrides or {}).items():
        if stage not in params['motion_backends'] or mode not in ('JAKA_MOVEL','CUROBO_SERVOJ'):raise ValueError('UNKNOWN_STAGE_OR_MOTION_BACKEND')
        params['motion_backends'][stage]=mode
    if version in ('1.2','1.3') and params['motion_backends']['preplace']!='CUROBO_SERVOJ':
        raise ValueError('AA0P0_V12_PREPLACE_REQUIRES_CUROBO')
    return params,bias,calibration

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--site',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--version',choices=('1.1','1.2','1.3'),default='1.1');parser.add_argument('--motion-backends-json',default='{}');a=parser.parse_args();site=a.site.resolve();out=a.output.resolve()
    if not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN'):raise PermissionError('CANONICAL_OWNER_REQUIRED')
    if site/'worklog/evidence' not in out.parents:raise ValueError('EVIDENCE_SCOPE_REQUIRED')
    out.mkdir(parents=True,exist_ok=False)
    sys.path[:0]=[str(site/'src'),str(site/'scripts'),str(site/'release/function-AA0F0'),str(site.parent/'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks')]
    from blocks.runner import PayloadSessions
    from blocks.live_payload import read_tool
    from blocks.place_runtime import execute_with_payload
    from ares_r.motion.mirror_native import snapshot
    from ares_r.manipulation.attached_collision import verify_attached_collision
    from base_monitor import BaseMonitor
    from motion_adapter import PlaceMotionAdapter
    params,bias,calibration=load_profile(site,json.loads(a.motion_backends_json),a.version);(out/'effective-parameters.json').write_text(json.dumps(params,ensure_ascii=False,indent=2)+'\n')
    spec=importlib.util.spec_from_file_location('scoped_existing_place',site/'scripts/run_dmp_place_demo.py');existing=importlib.util.module_from_spec(spec);spec.loader.exec_module(existing);existing.DEMO_ID=params['demo_id']
    sessions=PayloadSessions(site/'worklog/runtime/ros-business-payloads.sqlite');rows=sessions.active()
    if len(rows)!=1:raise ValueError('ONE_HELD_PAYLOAD_REQUIRED')
    sid=rows[0][0];held=sessions.get(sid);e=held['evidence'];geometry=e['binding']['geometry']
    if held['state']!='HELD_CONFIRMED' or held['object_type']!='tray':raise ValueError('HELD_TRAY_REQUIRED')
    if not (e.get('verification',{}).get('result')=='PASS' or e.get('pre_lift',{}).get('verification',{}).get('result')=='PASS'):raise ValueError('SOURCE_GRASP_PROOF_REQUIRED')
    tool=read_tool(site)
    id9_target={}
    if a.version in ('1.2','1.3'):
        from v12_policy import (verify_tool_binding, install_preplace_guard, bind_payload_identity,
                               reprofile_tray_geometry)
        from v12_descent import install_id9_absolute_descent
        if params['stages']['dmp_place']['descent_mode']!='CONTROLLER_LINEAR_MOVE':
            raise ValueError('AA0P0_V12_DESCENT_REQUIRES_JAKA_MOVEL')
        install_id9_absolute_descent(existing)
        try:
            proof=verify_tool_binding(tool,held,calibration)
            geometry=bind_payload_identity(geometry,sid)
            geometry=reprofile_tray_geometry(geometry,proof['tool_pose_mm_rad'])
        except ValueError as error:
            existing.save(out/'failure-diagnostics.json',dict(code=str(error),phase='PREFLIGHT_TOOL',
                reason='当前工具、持物工具、V1.2 工具配置或持物归属绑定不一致；未发送运动。'))
            sessions.close()
            raise
        existing.save(out/'tool-binding.json',proof)
        existing.save(out/'attached-identity-binding.json',dict(
            object_id=geometry['object_id'],revision=geometry['revision'],
            **geometry['place_identity_provenance']))
        existing.save(out/'task-tray-geometry.json',geometry['physical_model_provenance'])
        install_preplace_guard(existing,out,target_body=lambda:id9_target.get('position_m'))
    elif tool['tool_revision']!=held['tool_revision'] or tool['tool_revision']!=calibration['tool_revision']:raise ValueError('TOOL_CALIBRATION_CHANGED')
    verify_attached_collision(geometry,geometry['revision'])
    stop=out/'stop.request';monitor=BaseMonitor(None).start()
    def guard():
        if stop.exists():raise RuntimeError('STOP_REQUESTED')
        monitor.snapshot()
    def event(stage,state='START',**details):
        record=dict(stage=stage,state=state,details=details,at_unix=time.time());print(json.dumps(record),flush=True);existing.save(out/'status.json',record)
    def invalidate(reason):existing.api('/api/scene/invalidate',dict(reason=reason))
    try:
        monitor.wait_ready();existing.site_ceiling(params['required_site_max_velocity_rad_s'])
        adapter=PlaceMotionAdapter(existing,site,params,guard=guard,invalidate=invalidate,stop_file=stop,owner_token=os.environ['ARES_R_DEMO_CONSOLE_TOKEN'],snapshot=lambda arm:snapshot(site/'native/jaka_joint_mirror',arm));adapter.install()
        # Scan-yield XYZ and canonical center remain named reference positions.
        # Orientation compensation also aligns the scan-yield endpoint with the
        # compensated place orientation, avoiding an impossible initial lock.
        yield_T=np.asarray(params['scan_yield_pose']['T_body_tcp'],float);yield_T[:3,:3]=apply_orientation_bias(yield_T[:3,:3],bias)
        current=existing.tcp_of(existing.telemetry());distance=np.linalg.norm(current[:3,3]-yield_T[:3,3]);angle=Rotation.from_matrix(yield_T[:3,:3].T@current[:3,:3]).magnitude()
        if distance>.003 or angle>np.deg2rad(3):
            d=out/'00-scan-yield';d.mkdir();event('SCAN_YIELD_PREPARE',backend=params['motion_backends']['scan_yield'])
            payload=dict(arm='right',position_m=yield_T[:3,3].tolist(),orientation='EXPLICIT',explicit_rotation=yield_T[:3,:3].tolist(),speed_profile=params['platform']['motion_speed_profile'],scene_policy='FORCE_RESCAN',environment_avoidance='ON',attached_object_geometry=geometry,attached_object_revision=geometry['revision'])
            plan=existing.plan_leg(payload,'scan_yield',d,240,tolerance_deg=params['platform']['level_tolerance_deg'],rounds=1)
            event('SCAN_YIELD_EXECUTE');existing.execute_plan(plan,'scan_yield',d)
        raw_detect=existing.detect_place_target
        def detect(parameters,directory):
            for attempt in range(1,4):
                try:record=raw_detect(parameters,directory);break
                except SystemExit:
                    failed=load(Path(directory)/'detection.json');existing.save(Path(directory)/('detection-attempt%d.json'%attempt),failed)
                    if failed.get('raw_response')!='000,3020' or attempt==3:raise
            raw=copy.deepcopy(record);record['raw_detection']=raw
            record['detection_body_m_rad'][:3]=(np.asarray(raw['detection_body_m_rad'][:3])+np.asarray(bias['task_tcp_offset_m_rad'][:3])).tolist()
            if a.version in ('1.2','1.3'):
                id9_target['position_m']=list(record['detection_body_m_rad'][:3])
            source=(dict(source='AA0P0',version=a.version,policy='ZERO_TASK_BIAS') if a.version in ('1.2','1.3')
                    else dict(source='AA0F0-B',version='1.1',source_sha256=params['task_bias_source']))
            record['task_bias_binding']=dict(source,translation_frame='BODY',offset=bias['task_tcp_offset_m_rad'],additional_tcp_local_z_deg=bias['additional_tcp_local_z_deg'])
            existing.save(Path(directory)/'detection.json',record);return record
        existing.detect_place_target=detect
        original_orientation=existing.level_orientation
        def orientation(*args,**kwargs):
            r,yaw,branch=original_orientation(*args,**kwargs);return apply_orientation_bias(r,bias),yaw,branch
        existing.level_orientation=orientation
        original_payload=existing.place_plan_payload
        def payload(*args,**kwargs):
            request=original_payload(*args,**kwargs);request.update(orientation='EXPLICIT');request.pop('hard_level_manifold',None);return request
        if a.version=='1.1':
            existing.place_plan_payload=payload
        def valid_payload():
            actual=read_tool(site)
            if sessions.get(sid)['state']!='HELD_CONFIRMED' or actual['tool_revision']!=held['tool_revision']:raise ValueError('PAYLOAD_OR_TOOL_CHANGED')
            return dict(validated=True,geometry=geometry,tool_revision=actual['tool_revision'])
        event('PLACE_BEGIN',motion_backends=params['motion_backends'])
        dispatched=[False]
        def track(function):
            def call(*args,**kwargs):
                dispatched[0]=True
                return function(*args,**kwargs)
            return call
        existing.execute_plan=track(existing.execute_plan)
        existing.controller_body_move=track(existing.controller_body_move)
        try:
            result=execute_with_payload(existing,params,out/'place-execution',sessions,sid,validate_payload=valid_payload,return_center=True)
        except BaseException as error:
            if not dispatched[0] and sessions.get(sid)['state']=='UNCERTAIN':
                existing.save(out/'no-dispatch-held-retained.json',dict(session_id=sid,dispatch_attempted=False,error=str(error),policy='READONLY_PREPARATION_CANNOT_CHANGE_PHYSICAL_HOLD'))
                sessions.transition(sid,'UNCERTAIN','HELD_CONFIRMED')
            raise
        result.update(capability_version=a.version,motion_backends=params['motion_backends'],bias_source=params.get('task_bias_source','ZERO_TASK_BIAS'));existing.save(out/'result.json',result);event(result['terminal_state'],'SUCCEEDED')
    finally:
        monitor.close();sessions.close()
if __name__=='__main__':main()
