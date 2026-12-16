"""Read-only aggregation. Use the job clock, never add nested timer durations."""
import json,re,sys
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation

e=Path('worklog/evidence')
def read(p): return json.loads(p.read_bytes())
def rows(p): return list(map(json.loads,p.read_text().splitlines()))

def report(rid):
    p=e/'demo-console'/rid
    j=read(p/'slot-terminal.json')
    result=read(p/'native-run/result.json')
    code=j['demo_id']
    assert j['state']=='SUCCEEDED' and result['success'] and j['run_id']==rid
    d=dict(run=rid,code=code,terminal=j['stage'],payload=j['payload_state'],
           seconds=j['completed_at_unix']-j['started_at_unix'])
    if code.startswith('RD1'):
        assert j['payload_state']==('HELD_CONFIRMED' if code=='RD1F0' else 'RELEASED_CONFIRMED')
        log=(p/'execute.log').read_text()
        timing=re.findall(r'TIMING (\w+) PASS ([\d.]+)s',log)
        d['wait_s']=[float(v) for k,v in timing if k=='WAIT_STABLE']
        assert len(d['wait_s'])==4
        d['prep_wait_s']=sum(d['wait_s'][:3])
        d['scan_s']=float(dict(timing)['DMP_EPIC_SCAN'])
        ik=re.search(r"IK_PATH_READY points=(\d+).*nominal_send_s=([\d.]+)",log)
        if ik: d.update(ik_points=int(ik[1]), nominal_send_s=float(ik[2]))
        d['sequence_s']=float(dict(timing)['EXECUTE_PREPARED'])
        d['speed_hash']=read(p/'block-speed.json')['sha256']
        rpc=p/'d1-ready-session/rpc-timings.json'
        if rpc.exists():
            ids=[v['request_id'] for v in read(rpc) if v['command']=='SNAPSHOT']
            assert len(ids)==len(set(ids))==12
            d['snapshots']=len(ids)
        plan=rows(p/'motion-plans.jsonl')[0]['plan_id']
        root=e/'manual-pose'/plan
        order=read(root/'prepare/prepared.json')['manifest']['block_speed_stages']
        tm=read(root/'execute/sequence-timing.json')
        d['gaps_s']=tm['gaps_s']
        d['segments']=[]
        for i,k in enumerate(order):
            events=rows(root/('execute/segment-%s-execute/movel-native.jsonl'%(i+1)))
            samples=[r for r in events if r['event']=='feedback']
            t=np.array([r['elapsed_s'] for r in samples])
            y=np.array([r['tcp_mm_rad'] for r in samples])
            dt=t[3:]-t[:-3]
            v=np.linalg.norm(y[3:,:3]-y[:-3,:3],axis=1)/dt
            a=Rotation.from_euler('xyz',y[:,3:])
            w=(a[3:]*a[:-3].inv()).magnitude()/dt
            d['segments'].append(dict(stage=k,seconds=tm['arrivals'][i]-tm['dispatches'][i],
                mm=samples[0]['tcp_error_mm'],end_mm=samples[-1]['tcp_error_mm'],
                mm_s=events[0]['linear_speed_mm_s'],rad_s=events[0]['orientation_speed_rad_s'],
                peak_mm_s=float(max(v)),peak_rad_s=float(max(w))))
    return d

if __name__=='__main__':
    print(json.dumps([report(rid) for rid in sys.argv[1:]],indent=2))
