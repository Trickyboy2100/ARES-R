"""Supervised RD1F0 trial. No continuation of a PRE, no promotion of delivery status."""
from pathlib import Path
import json
import hashlib
import numpy as np
from scipy.spatial.transform import Rotation
from scale_lower_center import save, validate_transform, emit
from ares_r.motion.a0_transit import require_at
from ares_r.motion.tcp_profile import xyz_rpy_matrix
import d_pre

BUILD='D1-FETCH-TCP15-TRIAL-1'
REFERENCE='326db1bff4394f1f83a5c49a6c443c2e'

def require(ok,code):
    if not ok:
        raise RuntimeError('DMP_V2_'+code)

def trial_profile(site,row):
    import dmp_v2
    require(row['ros_code']=='RD1F0' and row['action']=='F' and not row.get('mode'),'TRIAL_SCOPE')
    cfg=d_pre.profile(site,row)
    trial=cfg.get('supervised_trial',{})
    require(cfg.get('commissioned') is False and trial.get('build')==BUILD and
            trial.get('pre_run')==REFERENCE,'PHYSICAL_COMMISSIONING_REQUIRED')
    root=Path(site)/'worklog/evidence/demo-console'/REFERENCE/'native-run'
    def read(name):
        p=root/name
        raw=p.read_bytes()
        require(not p.is_symlink() and hashlib.sha256(raw).hexdigest()==trial['proofs'][name],'PRE_RECORD_CHANGED')
        return json.loads(raw)
    result=read('result.json')
    analysis=read('d-pre-screen.json')
    from approach_only import verify_opening
    require(result['run_id']==REFERENCE and result['block_id']==analysis['block_id']=='RD1F0'
            and result['mode']=='PRE_V1' and result['arrival_verified'] is True
            and result['success'] is True and result['state']=='PREGRASP_REACHED'
            and result['runner_build']==analysis['build']==d_pre.BUILD
            and result['payload_state']=='GRIPPER_OPEN_CONFIRMED' and analysis['epic_id']==11
            and analysis['full_advisory']['blocked']==[] and analysis['code']=='PATH_SCREEN_PASSED',
            'PRE_RECORD_INVALID')
    verify_opening(row,result['arrival_opening_raw'])
    pre=validate_transform(analysis['target'])
    pre[:3,3]-=.055*pre[:3,2]
    require(np.allclose(pre,validate_transform(result['target_body']),atol=1e-8,rtol=0),'PRE_REFERENCE_INVALID')
    require_at(pre,validate_transform(result['actual_body']),'D1_PRE_RECEIPT')
    from ares_r.motion import block_speed as speed
    doc,_=speed.read(site)
    speed.check_site(site,'RD1F0',speed.resolve(doc,'RD1F0'))
    return dict(cfg,trial_target=analysis['target'])

def guard(source,row,cfg,out):
    from approach_only import check_active
    check_active(out.parent)
    check_active(out)
    require(trial_profile(source.ROOT,row)==cfg,'TRIAL_PROFILE_CHANGED')

def check_scan(source,row,cfg,out,result):
    from dmp_v2 import check_lower,expected_command,route_profile
    guard(source,row,cfg,out)
    det,slot,_,target=result
    require(det.get('success') is True and slot==route_profile(row,cfg) and
            det.get('meta',{}).get('request_command')==expected_command(row) and
            det.get('raw_response','').split(',')[5:7]==['2','11'],'TRIAL_SCAN_MISMATCH')
    ref=validate_transform(cfg['trial_target'])
    target=validate_transform(target)
    mm=float(np.linalg.norm(target[:3,3]-ref[:3,3])*1000)
    angle=float(np.degrees(Rotation.from_matrix(ref[:3,:3].T@target[:3,:3]).magnitude()))
    save(out/'trial-delta.json',dict(pre_run=REFERENCE,mm=mm,deg=angle))
    emit('D1_FULL_PATH_CHECK','START')
    try:
        actual=check_lower(source,cfg)['actual']
        d_pre.screen(source,row,cfg,out,target,actual,complete=True)
        guard(source,row,cfg,out)
    except Exception:
        emit('D1_FULL_PATH_CHECK','FAILED')
        raise
    emit('D1_FULL_PATH_CHECK','PASS')

def bind(source,row,cfg,out):
    from tcp_transition import require_prepared_tool
    from dmp_v2 import read_gripper
    execute=source.execute_prepared
    def checked(plan):
        guard(source,row,cfg,out)
        require_prepared_tool(source.ROOT,plan)
        root=source.ROOT/'worklog/evidence/manual-pose'/plan['plan_id']
        manifest=json.loads((root/'prepare/prepared.json').read_text())['manifest']
        proof=json.loads((out/'d-pre-screen.json').read_text())
        require(proof['scope']=='FULL' and proof['block_id']=='RD1F0'
                and proof['code']=='PATH_SCREEN_PASSED' and not proof['full_advisory']['blocked']
                and manifest['transfer_owner']==dict(block='RD1F0',run=out.parent.name)
                and manifest['arm']=='right' and manifest['control_mode']=='JAKA_MOVEL'
                and manifest['sequence_grippers']==[dict(before_segment=0,position_raw=400),
                                                   dict(before_segment=2,position_raw=0)]
                and manifest['block_speed_stages']==['pregrasp','advance']
                and len(manifest['sequence_body_poses'])==2,'TRIAL_PLAN_CHANGED')
        for pose,key in zip(manifest['sequence_body_poses'],('pre','grasp')):
            require(np.allclose(xyz_rpy_matrix(pose),proof['waypoints'][key],atol=1e-7,rtol=0),
                    'TRIAL_TARGET_CHANGED')
        guard(source,row,cfg,out)
        execute(plan)
        guard(source,row,cfg,out)
        closure=json.loads((root/'execute/gripper-before-2.json').read_text())
        require(closure['state']=='PASS' and closure['motion_sent'] is True and closure['target_raw']==0,
                'CLOSURE_PROOF_REQUIRED')
        held=read_gripper(source,holding=True)
        save(out/'d1-grasp-confirmed.json',dict(plan_id=plan['plan_id'],readings=held))
        guard(source,row,cfg,out)
        emit('D1_GRASP_CONFIRMED','CONFIRMED','HELD_CONFIRMED')
    source.execute_prepared=checked
