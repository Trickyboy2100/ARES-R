"""D station, approach-only commissioning. Never dispatch a full pick or place."""
import json
import math
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from ares_r.motion.tcp_profile import load_site_tcp, xyz_rpy_matrix
from ares_r.motion.a0_transit import require_at
import c0_route
import dmp_v2
from scale_lower_center import save, validate_transform

BUILD='D-TCP15-PRE-2'
CODES=('RD1F0','RD1P0','RD2F0','RD2P0')


def require(ok, reason):
    if not ok:
        raise RuntimeError('DMP_V2_'+reason)


def profile(site,row):
    code=row['ros_code']
    require(code in CODES and row['family']=='dmp_v2','WRONG_FAMILY')
    pick=code[3]=='F'
    left=code[2]=='1'
    require(row['epic_id']==(11 if pick else 2) and row['action']==code[3]
            and row['route']==('LEFT_DIAGONAL' if left else 'STANDARD')
            and row['motion_slot']==(1 if left else 6),'PRE_ROUTE_MISMATCH')
    path=Path(site)/dmp_v2.PROFILE_FILE
    require(path.is_file() and not path.is_symlink(),'SITE_PROFILE_REQUIRED')
    data=json.loads(path.read_text())['blocks'][code]
    require(data['revision']==row['revision'] and data['pre_epic_id']==row['epic_id'],'REVISION_CHANGED')
    mount=json.loads((Path(site)/'config/manual_saved_poses.json').read_text())['poses']['right/lower_center']
    tcp=load_site_tcp(site).right
    require(str(mount['revision'])==str(data['lower_center_revision']) and
            mount['tool_id']==tcp.slot==15 and
            np.allclose(tcp.flange_from_tcp,c0_route.k.tool,atol=1e-8,rtol=0),'PRE_TCP_OR_LOWER_CHANGED')
    offset=data.get('offset_detection_m_rad')
    if not left:
        require(data.get('offset_revision') and data.get('offset_evidence') and
                data.get('offset_epic_id')==row['epic_id'] and offset and
                data.get('pre_offset_revision')==data.get('offset_revision'),'SIEVE_OFFSET_REQUIRED')
    require(isinstance(offset,list) and len(offset)==6 and
            all(type(x) in (float,int) and math.isfinite(x) for x in offset),'OFFSET_INVALID')
    if left:
        require(offset==[0]*6,'D1_ZERO_OFFSET_REQUIRED')
    require(data.get('pre_enabled') is True and data.get('pre_evidence'),'PRE_REFERENCE_REQUIRED')
    validate_transform(data['pre_reference'])
    return data


def catalog(site,item):
    from contracts import BLOCKS, runner_directory
    code=item['block_id']
    if code not in CODES:
        return
    item.update(approach_callable=False,approach_build=BUILD)
    try:
        row=BLOCKS[code]
        require(item.get('expected_profile_revision')==row['revision'] and
                item.get('epic_id')==row['epic_id'] and
                item.get('reason') in ('','DMP_V2_PHYSICAL_COMMISSIONING_REQUIRED',
                                        'DMP_V2_SIEVE_OFFSET_NOT_REGISTERED'),'ROUTE_UNAVAILABLE')
        runner_directory(Path(site),row)
        profile(site,row)
    except (RuntimeError,ValueError,TypeError,KeyError,OSError) as exc:
        item['approach_reason']=str(exc)
        return
    item.update(approach_callable=True,approach_mode='PRE_V1',approach_reason='',
                approach_terminal='PREGRASP_REACHED' if code[3]=='F' else 'PREPLACE_REACHED')


def paths(src,row,target,lower):
    p=src.slot_path(row['motion_slot'],target)
    require(p['profile']['name']==row['route'],'PROFILE_CHANGED')
    if row['action']=='F':
        pre={'pre':p['pre']}
        rest=dict(grasp=p['grasp'],lift=p['above'],clearance=p['clearance'],lower=lower)
    else:
        pre={'clearance':p['clearance']} if row['route']=='LEFT_DIAGONAL' else {}
        pre['preplace']=p['above']
        rest=dict(descend=p['grasp'],retreat=p['retreat'],lower=lower)
    return pre,rest


def screen(src,row,cfg,out,target,state,*,complete=False):
    """Reuse the C continuous joint branch test. Only D determines its waypoints."""
    t=validate_transform(target)
    ref=validate_transform(cfg['pre_reference'])
    code=row['ros_code']
    left=code in ('RD1F0','RD1P0')
    diff=1000*(t[:3,3]-ref[:3,3])
    angle=math.degrees(Rotation.from_matrix(ref[:3,:3].T@t[:3,:3]).magnitude())
    xyz=t[:3,3]*1000
    tilt=np.degrees(np.arcsin(np.clip(np.abs(t[2,[2,0]]),0,1)))
    record=dict(build=BUILD,block_id=code,epic_id=row['epic_id'],target=t.tolist(),
                xyz_mm=xyz.tolist(),reference_delta_mm=diff.tolist(),
                reference_angle_deg=angle,tilt_deg=tilt.tolist(),
                policy='D1_BODY_WORKSPACE_V2' if left else 'D2_REGISTERED_REFERENCE',
                scope='FULL' if complete else 'PRE_V1')
    def reject(code,reason):
        record.update(reason=reason,code='DMP_V2_'+code)
        save(out/'d-pre-screen.json',record)
        raise RuntimeError(record['code']+' '+reason)
    if left:
        # Bounds are for the station, not an instruction to drive to a historical TCP.
        # The two paired ID11 campaigns set height, the docking study sets X/Y.
        lo,hi=np.array([600.,-310.,1080.]),np.array([770.,-115.,1118.])
        record.update(body_min_mm=lo.tolist(),body_max_mm=hi.tolist())
        if np.any(xyz<lo) or np.any(xyz>hi) or abs(diff[2])>20:
            reject('TARGET_OUTSIDE_D1_WORKSPACE',f'ID{row["epic_id"]} BODY mm {xyz.round(2).tolist()}，核对工位、模板与高度')
    elif np.max(np.abs(diff))>20:
        reject('SIEVE_REFERENCE_CHANGED',f'D2 偏置后目标变化 mm {diff.round(2).tolist()}')
    if angle>3 or max(tilt)>4.5 or (left and t[0,2]<.99):
        reject('PRE_ORIENTATION_CHANGED',f'参考姿态差 {angle:.2f}°，接近轴与夹持轴倾角 {tilt.round(2).tolist()}°')
    m=src.load('config/robot_world.json')['arms']['right']
    mount=xyz_rpy_matrix(m['base_xyz_m']+m['base_rpy_rad'])
    require(m['base_xyz_m']+m['base_rpy_rad']==cfg['pre_controller_mount'],'BASE_MOUNT_CHANGED')
    src.TOOL.require(state)
    require(state.get('controller_health_passed') is True and state.get('in_position') is True,
            'RIGHT_TOOL_OR_STATE_MISMATCH')
    start=mount@xyz_rpy_matrix(state['tcp_mm_rad'],mm=True)
    lower=dmp_v2.lower_target(src,cfg)
    require_at(lower,start,'DMP_LOWER')
    pre,rest=paths(src,row,t,lower)
    limits=src.load('config/jaka_mini2_motion.site.json')
    full=dict(pre,**rest)
    record.update(waypoints={k:v.tolist() for k,v in full.items()},pre_steps=list(pre))
    try:
        record['pre']=c0_route.assess(start,state['actual_rad'],pre,limits)
        record['full_advisory']=c0_route.assess(start,state['actual_rad'],full,limits)
    except ValueError as exc:
        reject('BRANCH_UNVERIFIED',str(exc))
    report=record['full_advisory' if complete else 'pre']
    if report['blocked']:
        segment=report['blocked'][0]
        detail=report['segments'].get(segment)
        reason=segment+' 关节圈数变化'
        if detail:
            reason=(f"{segment} J{detail['axis']} 最小限位余量 {detail['min_joint_margin_deg']:.2f}°，"
                    f"可达余量 {detail['reach_margin_mm']:.2f} mm，中线余量 {detail['midline_margin_mm']:.2f} mm，"
                    f"最大关节步长 {detail['max_joint_step_deg']:.2f}°")
        reject('FULL_PATH_REJECTED' if complete else 'PRE_PATH_REJECTED',
               f"{reason}，目标 BODY mm {xyz.round(2).tolist()}。核对停靠位后重新检测")
    record.update(code='PATH_SCREEN_PASSED')
    save(out/'d-pre-screen.json',record)
    return full if complete else pre


def approach(ctx):
    """Reuse the A/C proof contract, pre-only RPC fencing and independent arrival readback."""
    from tcp_transition import require_prepared_tool
    from approach_only import check_active
    src,row,out=ctx.src,ctx.row,ctx.out
    cfg=json.loads((out.parent/'dmp-v2-profile.json').read_text())
    def guard():
        check_active(out)
        check_active(out.parent)
        require(profile(src.ROOT,row)==cfg,'PROFILE_CHANGED')
    with ctx.step('DMP_CHECK_LOWER_CENTER'):
        guard()
        dmp_v2.check_lower(src,cfg)
        if not ctx.pick:
            dmp_v2.read_gripper(src,True)
            ctx.payload='HELD_CONFIRMED'
    with ctx.step('SCAN_ID'+str(row['epic_id'])):
        guard()
        src.bind=lambda config,action:dmp_v2.bind_epic(config,row,cfg,ctx.client_type)
        detection,slot,_,target=src.scan_slot(row['motion_slot'],out,action=row['action'])
        require(slot==dmp_v2.route_profile(row,cfg) and detection.get('success') is True and
                detection.get('meta',{}).get('request_command')==dmp_v2.expected_command(row) and
                detection.get('raw_response','').split(',')[5:7]==['2',str(row['epic_id'])],
                'PRE_DETECTION_MISMATCH')
    with ctx.step('DMP_PRE_PATH_CHECK'):
        guard()
        state=dmp_v2.check_lower(src,cfg)['actual']
        steps=screen(src,row,cfg,out,target,state)
    if ctx.pick:
        with ctx.step('OPEN_FOR_PREGRASP'):
            guard()
            src.grip(400,out)
            dmp_v2.read_gripper(src,False)
            ctx.payload='GRIPPER_OPEN_CONFIRMED'
    else:
        dmp_v2.read_gripper(src,True)
    goal=steps['pre' if ctx.pick else 'preplace']
    def move():
        for i,(name,waypoint) in enumerate(steps.items()):
            guard()
            if i==0:
                dmp_v2.check_lower(src,cfg)
            else:
                require_at(steps['clearance'],ctx.actual(),'DMP_CLEARANCE')
            pose=[*waypoint[:3,3].tolist(),*Rotation.from_matrix(waypoint[:3,:3]).as_euler('xyz').tolist()]
            plan=src.rpc('manual_pose_prepare',dict(arm='right',frame='BODY',pose=pose,
                translation_unit='m',rotation_unit='rad',control_mode='JAKA_MOVEL',linear_speed_mm_s=40))
            require_prepared_tool(src.ROOT,plan)
            packet=json.loads((src.ROOT/'worklog/evidence/manual-pose'/plan['plan_id']/'prepare/prepared.json').read_text())
            m=packet['manifest']
            require(m['arm']=='right' and m['control_mode']=='JAKA_MOVEL' and
                    not any(k in m for k in ('sequence_body_poses','sequence_grippers','a0_transit')) and
                    np.allclose(xyz_rpy_matrix(m['target_body_m_rad']),waypoint,atol=1e-7,rtol=0),'PRE_PLAN_CHANGED')
            save(out/('d-pre-plan-'+name+'.json'),plan)
            guard()
            src.execute_prepared(plan)
    return ctx.transfer(goal,move)


def relative_offset(row,pair):
    """Both matrices map TCP into BODY, in metres, at the same docking."""
    require(row['ros_code'] in ('RD2F0','RD2P0') and pair['block_id']==row['ros_code']
            and pair['epic_id']==row['epic_id'] and pair['frame']=='BODY'
            and pair['unit']=='m', 'PAIR_MISMATCH')
    left=validate_transform(pair['left_reference'])
    right=validate_transform(pair['right_target'])
    delta=np.linalg.inv(left)@right
    require(right[1,3]<left[1,3],'RIGHT_TARGET_NOT_ON_BODY_RIGHT')
    values=[*(delta[:3,3]*1000),*Rotation.from_matrix(delta[:3,:3]).as_euler('xyz',degrees=True)]
    return dict(block_id=row['ros_code'],epic_id=row['epic_id'],frame='DETECTION',
                offset_mm_deg=list(map(float,values)),registered=False)
