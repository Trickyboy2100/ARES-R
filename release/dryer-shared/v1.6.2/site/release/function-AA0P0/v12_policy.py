"""AA0P0 V1.2: live tool/payload binding and fixed-endpoint diagnostics."""
from pathlib import Path
import copy
import json
import math
import re

TARGET_COLLISION_RADIUS_M = .080
PREPLACE_TRIAL_COMPLETE = 'PREPLACE_REACHED_HOLDING'


def local_target_collision(request, endpoint_joints, center_body_m, *, radius_m=TARGET_COLLISION_RADIUS_M):
    """Check complete boxes intersecting the target sphere; do not alter the planner world."""
    import numpy as np
    from ares_r.motion.independent_path_validation import _quaternion_rotation, validate_dense_world

    center=np.asarray(center_body_m,dtype=float)
    if center.shape!=(3,) or not np.isfinite(center).all() or not math.isfinite(radius_m) or radius_m<=0:
        raise ValueError('AA0P0_INVALID_TARGET_COLLISION_REGION')
    body_model=np.asarray(request['T_body_model'],dtype=float)
    point=body_model[:3,:3].T@(center-body_model[:3,3])
    scene=request['compiled_scene']
    near={}
    for name,box in scene['cuboids'].items():
        pose=np.asarray(box['pose'],dtype=float)
        local=_quaternion_rotation(pose[3:]).T@(point-pose[:3])
        distance=np.linalg.norm(np.maximum(np.abs(local)-np.asarray(box['dims'])/2.,0.))
        if distance<=radius_m:
            near[name]=box
    result=dict(target_body_m=center.tolist(),radius_mm=radius_m*1000.,
                scope='PREPLACE_ENDPOINT_ID9_NEIGHBORHOOD',full_world_unchanged=True,
                selected_obstacle_count=len(near),selected_obstacle_ids=sorted(near))
    if not near:
        return dict(result,state='NO_INTERSECTING_PRIMITIVES')
    # This projected world exists only for the additional read-only check.
    projected=dict(request,compiled_scene=dict(scene,cuboids=near))
    checked=validate_dense_world([endpoint_joints,endpoint_joints],projected)
    return dict(result,state='CLEAR' if checked['collision_free'] else 'BLOCKED',
        min_signed_gap_mm=1000.*checked['min_clearance_m'],
        limiting_object_id=checked['limiting_object_id'],
        limiting_robot_component_id=checked['limiting_robot_component_id'])


def bind_payload_identity(geometry, session_id):
    """Give the held object a scoped ID outside the camera's per-scan namespace."""
    from ares_r.manipulation.attached_collision import verify_attached_collision
    from ares_r.manipulation.attached_world import seal

    verify_attached_collision(geometry)
    if not re.fullmatch(r'[0-9a-f]{32}',str(session_id)):
        raise ValueError('AA0P0_V12_INVALID_PAYLOAD_SESSION_ID')
    original=geometry['object_id']
    ownership=geometry.get('point_ownership') or {}
    if ownership.get('policy')!='SOURCE_OBSERVED_PAYLOAD_V1' or ownership.get('object_id')!=original:
        raise ValueError('AA0P0_V12_PAYLOAD_OWNERSHIP_BINDING_REQUIRED')
    renamed=copy.deepcopy(geometry)
    renamed['object_id']='held_aa0p0_'+session_id
    renamed['point_ownership']['object_id']=renamed['object_id']
    renamed['place_identity_provenance']=dict(policy='AA0P0_V12_SEPARATE_HELD_ID_NAMESPACE',
        source_object_id=original,source_attachment_revision=geometry['revision'])
    rebound=seal(renamed)
    verify_attached_collision(rebound)
    return rebound


def reprofile_tray_geometry(geometry, tool_pose_mm_rad):
    """AA0P0 trial: TCP X/Z plane, full 180 mm footprint, 5 mm max thickness."""
    import numpy as np
    from itertools import product
    from ares_r.motion.se3 import pose_mm_rad_to_matrix
    from ares_r.manipulation.attached_collision import verify_attached_collision
    from ares_r.manipulation.attached_world import seal

    verify_attached_collision(geometry)
    original_dims=np.asarray(geometry['object_dimensions_m'],dtype=float)
    if (not geometry.get('clamped_segment')
            or not np.allclose(original_dims[:2],[.16,.10],rtol=0.,atol=1e-6)):
        raise ValueError('AA0P0_V12_MEASURED_PROFILE_REQUIRES_180X100_TRAY')
    tool=np.asarray(pose_mm_rad_to_matrix(tool_pose_mm_rad),dtype=float)
    old_tcp_object=np.linalg.inv(tool)@np.asarray(geometry['T_link6_object'])
    # In the approved level place pose, TCP -Y points BODY +Z.
    normal=np.array([0.,-1.,0.])
    length=old_tcp_object[:3,0]-normal*np.dot(normal,old_tcp_object[:3,0])
    if np.linalg.norm(length)<.90:
        raise ValueError('AA0P0_V12_TRAY_LENGTH_NOT_IN_TCP_PLANE')
    length/=np.linalg.norm(length)
    width=np.cross(normal,length)
    exposed=np.eye(4)
    exposed[:3,:3]=np.column_stack([length,width,normal])
    exposed[:3,3]=old_tcp_object[:3,3]-normal*np.dot(normal,old_tcp_object[:3,3])
    full=exposed.copy()
    full[:3,3]-=.01*length
    clamped=exposed.copy()
    clamped[:3,3]-=.09*length
    full_link=tool@full
    signs=np.asarray(list(product((-1.,1.),repeat=3)))
    padding=float(geometry['inflation_m'])
    envelope_dims=np.array([.18,.10,.005])
    corners=signs*(envelope_dims/2.+padding)@full_link[:3,:3].T+full_link[:3,3]
    low,high=corners.min(axis=0),corners.max(axis=0)
    rebound=copy.deepcopy(geometry)
    rebound.update(T_link6_object=(tool@exposed).tolist(), object_dimensions_m=[.16,.10,.005],
        link6_aabb=dict(center_m=((low+high)/2.).tolist(),dims_m=(high-low).tolist(),
                       half_extents_m=((high-low)/2.).tolist()))
    rebound['clamped_segment'].update(T_link6_object=(tool@clamped).tolist(),
                                      dimensions_m=[.02,.10,.005])
    ownership=rebound['point_ownership']
    points=np.asarray(ownership['points_link6_m'],dtype=float)
    # The old tall model's sample ownership is not valid outside the new tray.
    local=(points-full_link[:3,3])@full_link[:3,:3]
    owned=np.all(np.abs(local)<=envelope_dims/2.+1e-9,axis=1)
    ownership['points_link6_m']=points[owned].tolist()
    if not np.any(owned):
        ownership['policy']='AA0P0_V12_RETAIN_ALL_OBSERVED_POINTS'
    rebound['geometry_policy']='AA0P0_V12_PHYSICAL_TRAY_TCP_PLANE_V1'
    rebound['physical_model_provenance']=dict(
        policy=rebound['geometry_policy'],source_revision=geometry['revision'],
        tcp_center_plane='TCP_XZ',tcp_up_axis='-Y',whole_dimensions_m=envelope_dims.tolist(),
        central_length_m=.10,central_thickness_m=.005,thin_end_lengths_m=[.04,.04],
        thin_end_collision_upper_bound_m=.005,thin_end_actual_thickness='NOT_SPECIFIED',
        lateral_longitudinal_anchor='PRESERVED_FROM_BOUND_GRASP',observed_samples_retained=int(owned.sum()),
        original_observed_samples=len(points),inflation_m=padding)
    fixed=seal(rebound)
    verify_attached_collision(fixed)
    return fixed


def execute_preplace_trial(existing, params, output, *, session_id, validate_payload):
    """Use the known stage stop point, with no descent, release or retreat."""
    output=Path(output)
    trial=copy.deepcopy(params)
    stage=trial['stages']['dmp_place']
    if stage.get('plan_direct_to_place'):
        raise ValueError('AA0P0_TRIAL_REQUIRES_PREPLACE')
    stage['skip_preplace_within_tolerance_m']=0.0
    proof=validate_payload()
    if proof.get('validated') is not True:
        raise ValueError('AA0P0_TRIAL_PAYLOAD_NOT_VALIDATED')
    geometry=proof['geometry']
    output.mkdir(parents=True,exist_ok=False)
    existing.save(output/'payload-before.json',proof)
    original_plan=existing.plan_leg
    original_execute=existing.execute_plan
    original_body=existing.controller_body_move
    original_subprocess=existing.subprocess

    def plan(payload,label,*args,**kwargs):
        if label!='preplace':
            raise RuntimeError('AA0P0_TRIAL_PREPLACE_ONLY')
        return original_plan(dict(payload,attached_object_geometry=geometry,
               attached_object_revision=geometry['revision']),label,*args,**kwargs)

    def execute(record,label,*args,**kwargs):
        if label!='preplace':
            raise RuntimeError('AA0P0_TRIAL_PREPLACE_ONLY')
        validate_payload()
        return original_execute(record,label,*args,**kwargs)

    def blocked(*args,**kwargs):
        raise RuntimeError('AA0P0_TRIAL_DESCENT_AND_RELEASE_DISABLED')

    class TrialSubprocess:
        def __getattr__(self,name):
            return getattr(original_subprocess,name)
        def run(self,args,*a,**kw):
            command=[str(x) for x in args] if isinstance(args,(tuple,list)) else []
            if any(Path(item).name==Path(existing.GRIPPER).name and command[i+1]=='move'
                   for i,item in enumerate(command[:-1])):
                return blocked()
            return original_subprocess.run(args,*a,**kw)

    existing.plan_leg,existing.execute_plan=plan,execute
    existing.controller_body_move,existing.subprocess=blocked,TrialSubprocess()
    try:
        result=existing.stage_place(trial,output/'place',True,stop_after='preplace')
        arrival=existing.load(output/'place/stop-after-preplace.json')
        if (result.get('state')!='AT_PREPLACE' or arrival.get('state')!='AT_PREPLACE'
                or arrival.get('tool_id')!=3 or
                not 0.<=float(arrival['error_m'])<=params['platform']['arrival_tolerance_m']):
            raise RuntimeError('AA0P0_TRIAL_PREPLACE_NOT_CONFIRMED')
        validate_payload()
        return dict(success=True,terminal_state=PREPLACE_TRIAL_COMPLETE,
                    full_place_completed=False,automatic_resume=False,
                    descent_dispatched=False,release_dispatched=False,
                    payload_session_id=session_id,arrival=arrival)
    finally:
        existing.plan_leg,existing.execute_plan=original_plan,original_execute
        existing.controller_body_move,existing.subprocess=original_body,original_subprocess


def goal_collision_details(error):
    raw = str(error).split('INVALID_GOAL_COLLISION: ',1)[-1]
    raw = re.sub(r'\\+"', '"', raw).lstrip()
    try:
        values, _ = json.JSONDecoder().raw_decode(raw)
    except ValueError:
        return [], None
    # Each entry is one IK candidate's per-object signed gap table in meters.
    if isinstance(values,dict):
        values=[values]
    if not isinstance(values,list):
        return [], None
    gaps={}
    for table in values:
        if not isinstance(table,dict):
            continue
        for name,gap in table.items():
            if type(gap) in (int,float) and math.isfinite(gap) and gap<=0.:
                gaps[name]=min(gap,gaps.get(name,0.))
    ordered=sorted(gaps.items(),key=lambda item:item[1])
    if not ordered:
        return [], None
    return [dict(object=name,clearance_mm=round(gap*1000,2))
            for name,gap in ordered[:5]], round(-ordered[0][1]*1000,2)


def verify_tool_binding(actual, held, calibration):
    revision = actual.get('tool_revision')
    if (calibration.get('required_tool_id') != 3
            or actual.get('tool_data', {}).get('tool_id') != 3
            or not revision or revision != calibration.get('tool_revision')):
        raise ValueError('AA0P0_V12_LIVE_TCP3_CHANGED')
    if revision != held.get('tool_revision'):
        raise ValueError('AA0P0_V12_PAYLOAD_TCP3_CHANGED')
    return dict(tool_id=3, tool_revision=revision, tool_pose_mm_rad=actual['tool_data']['pose_mm_rad'],
                payload_tool_revision=held['tool_revision'], policy='EXACT_SITE_TCP3_AND_HELD_MATCH')


def install_preplace_guard(existing, output, *, target_body=None):
    output = Path(output)
    original = existing.plan_request

    def request(trial, deadline_s, tag, mode, progress=None):
        handle, error, waits = original(trial, deadline_s, tag, mode, progress)
        if not tag.startswith('preplace_'):
            return handle, error, waits
        target=target_body() if target_body is not None else None
        if handle is not None:
            if target_body is not None:
                if target is None:
                    raise RuntimeError('AA0P0_ID9_TARGET_REQUIRED_FOR_LOCAL_COLLISION_CHECK')
                artifact=Path(existing.ROOT)/handle['plan_artifact']
                request_data=existing.load(artifact/'planner_request.json')
                plan=existing.load(artifact/'planning.json')
                checked=local_target_collision(request_data,plan['trajectory_points_rad'][-1],target)
                existing.save(output/'local-target-collision.json',checked)
                if checked['state']=='BLOCKED':
                    raise RuntimeError('AA0P0_LOCAL_TARGET_COLLISION: '+str(checked['limiting_object_id']))
            return handle, error, waits
        error = str(error)
        code = next((c for c in ('INVALID_START_COLLISION', 'INVALID_GOAL_COLLISION')
                     if c in error), None)
        if not code:
            return handle, error, waits
        offenders,worst = goal_collision_details(error) if code=='INVALID_GOAL_COLLISION' else ([],None)
        endpoint = '终点' if code == 'INVALID_GOAL_COLLISION' else '起点'
        reason = f'预放置{endpoint}被碰撞模型拒绝；不再对同一请求切换求解模式。'
        if offenders:
            reason += f" 模型对象 {offenders[0]['object']}，重叠 {worst} mm。"
        if code=='INVALID_GOAL_COLLISION':
            # This is a preplace endpoint, not a vertical release-path check.
            existing.save(output/'preplace-goal-collision.json',dict(
                label='preplace', reason=code, penetration_mm=worst, offenders=offenders,
                target_body_m=trial.get('position_m'),
                advice='这是预放置终点检查，不是下降检查。需分别核对完整持物模型、ID9 与下降扫掠；不可由此推算下降量或删除障碍。'))
        proof = dict(code=code, phase='PLAN_PREPLACE', reason=reason, mode=mode,
                     offenders=offenders, modeled_penetration_mm=worst,
                     preplace_motion_dispatched=False, planner_retry=False,
                     next_check='VERIFY_ID9_PLACE_TARGET_AND_ATTACHED_GEOMETRY')
        if target is not None:
            proof['target_local_check']=dict(center_body_m=target,radius_mm=80.0,
                state='NOT_RUN_FULL_WORLD_REJECTED',full_world_unchanged=True)
        existing.save(output/'endpoint-rejection.json', dict(proof, request=trial, error=error))
        existing.save(output/'failure-diagnostics.json', proof)
        raise RuntimeError(f'{code}: {reason}')

    existing.plan_request = request
