"""D1 left tray supervised placement. Start and finish at the saved lower_center."""
from pathlib import Path
import json
import numpy as np
from ares_r.motion.tcp_profile import xyz_rpy_matrix
from scale_lower_center import emit,save
from d_pre import require,profile,screen
from approach_only import check_active
import dmp_v2

BUILD='D1-PLACE-TCP15-TRIAL-1'
LEGS=('clearance','preplace','descend','retreat','lower')

def trial_profile(site,row):
    from ares_r.motion import block_speed as speed
    require(row['ros_code']=='RD1P0' and row['action']=='P' and not row.get('mode'),'PLACE_TRIAL_SCOPE')
    cfg=profile(site,row)
    require(cfg.get('commissioned') is False and cfg.get('supervised_trial',{}).get('build')==BUILD
            and cfg['pre_epic_id']==2,'PLACE_PROFILE_REQUIRED')
    doc,_=speed.read(site)
    speed.check_site(site,'RD1P0',speed.resolve(doc,'RD1P0'))
    return cfg

def guard(source,row,cfg,out):
    check_active(out.parent)
    check_active(out)
    require(trial_profile(source.ROOT,row)==cfg,'PLACE_PROFILE_CHANGED')

def check_scan(source,row,cfg,out,result):
    guard(source,row,cfg,out)
    det,slot,_,target=result
    require(det.get('success') is True and slot==dmp_v2.route_profile(row,cfg) and
            det.get('meta',{}).get('request_command')==dmp_v2.expected_command(row) and
            det.get('raw_response','').split(',')[5:7]==['2','2'],'PLACE_SCAN_MISMATCH')
    emit('D1_PLACE_PATH_CHECK','START','HELD_CONFIRMED')
    try:
        actual=dmp_v2.check_lower(source,cfg)['actual']
        steps=screen(source,row,cfg,out,target,actual,complete=True)
        require(tuple(steps)==LEGS and np.allclose(steps['preplace'][:3,3]-target[:3,3],[0,0,.07]),
                'PLACE_CLEARANCE_CHANGED')
        guard(source,row,cfg,out)
    except Exception:
        emit('D1_PLACE_PATH_CHECK','FAILED')
        raise
    emit('D1_PLACE_PATH_CHECK','PASS','HELD_CONFIRMED')

def bind(source,row,cfg,out):
    from tcp_transition import require_prepared_tool
    original=source.execute_prepared
    def execute(plan):
        guard(source,row,cfg,out)
        require_prepared_tool(source.ROOT,plan)
        root=source.ROOT/'worklog/evidence/manual-pose'/plan['plan_id']
        manifest=json.loads((root/'prepare/prepared.json').read_text())['manifest']
        proof=json.loads((out/'d-pre-screen.json').read_text())
        require(proof['scope']=='FULL' and proof['block_id']=='RD1P0' and proof['epic_id']==2
                and proof['code']=='PATH_SCREEN_PASSED' and not proof['full_advisory']['blocked']
                and manifest['transfer_owner']==dict(block='RD1P0',run=out.parent.name)
                and manifest['arm']=='right' and manifest['control_mode']=='JAKA_MOVEL'
                and manifest['sequence_grippers']==[dict(before_segment=3,position_raw=400)]
                and manifest['block_speed_stages']==list(LEGS)
                and len(manifest['sequence_body_poses'])==5,'PLACE_PLAN_CHANGED')
        for pose,key in zip(manifest['sequence_body_poses'],LEGS):
            require(np.allclose(xyz_rpy_matrix(pose),proof['waypoints'][key],atol=1e-7,rtol=0),
                    'PLACE_TARGET_CHANGED')
        dmp_v2.read_gripper(source,holding=True)
        guard(source,row,cfg,out)
        original(plan)
        path=root/'execute/gripper-before-3.json'
        require(path.is_file() and dmp_v2.release_evidence(source,out)==str(path),'RELEASE_EVIDENCE_MISSING')
        save(out/'d1-release-confirmed.json',dict(plan_id=plan['plan_id'],proof=str(path)))
        emit('GRIPPER_RELEASE_CONFIRMED','CONFIRMED','RELEASED_CONFIRMED')
        guard(source,row,cfg,out)
    source.execute_prepared=execute
