"""Record ID3 pairs only: no arm, gripper, base, prepare or execute calls."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import numpy as np
from scipy.spatial.transform import Rotation
from pregrasp import EpicClient, detection_dict, transform_xyz_rpy

ROOT = Path(__file__).resolve().parents[2]

def save(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False))
    temp.replace(path)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--batch', type=int, choices=(1,2,3), required=True)
    p.add_argument('--session', required=True)
    a = p.parse_args()
    if not a.session.replace('-','').replace('_','').isalnum():
        raise ValueError('invalid session')
    out = ROOT/'worklog/evidence/id3-three-stations'/a.session/f'batch-{a.batch}'
    out.mkdir(parents=True, exist_ok=False)
    cfg = json.loads((ROOT/'config/system.json').read_text())
    world = json.loads((ROOT/'config/robot_world.json').read_text())
    slots = json.loads((ROOT/'worklog/runtime/operations/state.json').read_text())['dryer']['slots']
    mount = world['arms']['right']
    base = transform_xyz_rpy(mount['base_xyz_m'],mount['base_rpy_rad'])
    profile = cfg['epic']['task_profiles']['right_place_rightmost']
    assert profile['command']=='320,2,3,1,1,0'
    context=dict(profile=profile,mount=mount,slots=slots,started_at_unix=time.time(),physical_motion=False,
                 policy='10 independent pairs, exactly 20 detection attempts; no replacement of failed pairs',
                 source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    save(out/'context.json', context)
    client = EpicClient(cfg['epic']);client.detection_max_attempts=1
    pairs=[];ids=set();targets=[];durations=[]
    for g in range(1,11):
        pair=dict(group=g,samples=[])
        for i in (1,2):
            start=time.monotonic();sample=dict(index=i,started_at_unix=time.time())
            try:
                d=detection_dict(client._detect_profile('right_place_rightmost','place:dryer_shared_slot'))
                sample['detection']=d
                if not d['success']:raise ValueError(str(d['error']))
                if not d['request_id'] or d['request_id'] in ids:raise ValueError('duplicate request ID')
                ids.add(d['request_id'])
                v=np.array(d['pose']['values'],float)
                if v.shape!=(6,) or not np.isfinite(v).all():raise ValueError('invalid pose')
                anchor=base@transform_xyz_rpy(v[:3],v[3:])
                sample['anchor_body']=anchor.tolist();sample['targets_body']={}
                for name,slot in slots.items():
                    if slot.get('offset_frame')!='DETECTION':continue
                    o=slot['offset_m_rad']
                    sample['targets_body'][name]=(anchor@transform_xyz_rpy(o[:3],o[3:])).tolist()
                t=np.array(sample['targets_body']['lower_middle'])
                targets.append(t[:3,3]*1000)
                sample['state']='SUCCESS'
            except Exception as e:
                sample.update(state='FAILED',error=str(e))
            sample['elapsed_s']=time.monotonic()-start;durations.append(sample['elapsed_s'])
            pair['samples'].append(sample)
            save(out/f'pair-{g:02d}.json',pair)
        s1,s2=pair['samples']
        if s1['state']==s2['state']=='SUCCESS':
            x,y=[np.array(s['targets_body']['lower_middle']) for s in (s1,s2)]
            delta=float(np.linalg.norm(x[:3,3]-y[:3,3])*1000)
            angle=float(np.degrees(Rotation.from_matrix(x[:3,:3].T@y[:3,:3]).magnitude()))
            pair.update(position_delta_mm=delta,rotation_delta_deg=angle,consistent=delta<=5+1e-9 and angle<=2+1e-9)
        else:pair['consistent']=False
        pairs.append(pair);save(out/f'pair-{g:02d}.json',pair)
        print(json.dumps(dict(group=g,consistent=pair['consistent'],position_delta_mm=pair.get('position_delta_mm'),rotation_delta_deg=pair.get('rotation_delta_deg')),ensure_ascii=False),flush=True)
    summary=dict(batch=a.batch,groups=10,attempts=20,successful_detections=sum(s['state']=='SUCCESS' for p in pairs for s in p['samples']),consistent_pairs=sum(p['consistent'] for p in pairs),elapsed_s=time.time()-context['started_at_unix'],mean_detection_s=float(np.mean(durations)),finished_at_unix=time.time(),physical_motion=False)
    if targets:
        xyz=np.array(targets);summary.update(slot5_mean_body_mm=xyz.mean(axis=0).tolist(),slot5_range_body_mm=np.ptp(xyz,axis=0).tolist(),slot5_std_body_mm=xyz.std(axis=0).tolist())
    save(out/'summary.json',summary)
    print(json.dumps(dict(path=str(out),summary=summary),ensure_ascii=False),flush=True)

if __name__=='__main__':main()
