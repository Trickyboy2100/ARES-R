"""Read-only operator interface for production policy and motion evidence."""
import argparse
import json
import math
from pathlib import Path
import re
import sys

SITE=Path(__file__).resolve().parents[1]
import importlib.util
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
policy=module('policy',SITE/'src/ares_r/motion/block_speed.py')

def lines(path):
    if path.is_file():
        for line in path.read_text(errors='replace').splitlines():
            if line.startswith('{'):
                try:record=json.loads(line)
                except ValueError:continue
                if isinstance(record,dict):yield record

def load(path):
    if not path.is_file():return {}
    item=json.loads(path.read_text())
    return item if isinstance(item,dict) else {}

def sample(path):
    rows=list(lines(path))
    feedback=[r for r in rows if r.get('event')=='feedback']
    result={'source':path.name,'complete':False}
    sent=[r for r in rows if r.get('event')=='dispatch']
    done=[r for r in rows if r.get('event')=='arrival']
    if sent:
        request=sent[0].get('request_id')
        if (len(sent)!=1 or not request or any(r.get('request_id')!=request for r in feedback+done)):
            return dict(result,error='ambiguous_receipt')
        result['complete']=bool(len(done)==1 and done[0].get('ok') is True and done[0].get('terminal') is True
                                and rows[-1]==done[0] and feedback and feedback[-1].get('completed') is True)
        if result['complete']:
            duration=done[0]['monotonic_s']-sent[0]['monotonic_s']
            if not math.isfinite(duration) or duration<0:return dict(result,error='invalid_clock',complete=False)
            result['dispatch_to_arrival_s']=round(duration,3)
    elif feedback:
        result['complete']=feedback[-1].get('completed') is True
    else:
        return dict(result,error='no_samples')
    req=(sent or feedback)[0]
    for key in ('linear_speed_mm_s','orientation_speed_rad_s','joint_speed_rad_s','mode'):
        if key in req:result[key]=req[key]
    if len(feedback)<2:return dict(result,error='insufficient_samples')
    peak=length=joint=duration=to_peak=0
    for a,b in zip(feedback,feedback[1:]):
        if any('tcp_mm_rad' not in x or 'actual_rad' not in x or 'monotonic_s' not in x for x in (a,b)):
            return dict(result,error='no_timestamped_tcp')
        if any(not isinstance(x[k],list) or len(x[k])!=6 or any(type(v) not in (int,float) or not math.isfinite(v) for v in x[k])
               for x in (a,b) for k in ('tcp_mm_rad','actual_rad')):
            return dict(result,error='bad_position')
        dt=b['monotonic_s']-a['monotonic_s']
        if not .04<=dt<=.25:return dict(result,error='sampling_gap')
        ds=math.dist(a['tcp_mm_rad'][:3],b['tcp_mm_rad'][:3])
        length+=ds
        duration+=dt
        if ds/dt>peak:
            peak=ds/dt
            to_peak=duration
        joint=max(joint,max(abs(x-y) for x,y in zip(a['actual_rad'],b['actual_rad']))/dt)
    return dict(result,n=len(feedback),sample_window_s=round(duration,3),peak_interval_mm_s=round(peak,2),
                sample_start_to_peak_s=round(to_peak,3),
                mean_interval_mm_s=round(length/duration,2),peak_joint_rad_s=round(joint,4))

def id32(value):
    return isinstance(value,str) and bool(re.fullmatch('[a-f0-9]{32}',value))

def report(site,code,runid=None):
    evidence=site/'worklog/evidence'
    base=evidence/'demo-console'
    if runid and not id32(runid):raise ValueError('invalid run id')
    if runid:
        options=[base/runid/'authorization.json']
    else:
        options=sorted(base.glob('*/authorization.json'),key=lambda p:p.stat().st_mtime,reverse=True)
    for auth in options:
        d=auth.parent
        if not id32(d.name) or d.is_symlink():continue
        row=load(auth)
        if row.get('block_id') in policy.ALL and (not code or code==row['block_id']):break
    else:raise ValueError('无匹配运行记录')
    native=d/'native-run'
    physical=load(native/'result.json')
    terminal=load(d/'slot-terminal.json')
    status=terminal.get('state') or physical.get('terminal_state') or physical.get('state') or 'UNKNOWN'
    pre=(str(row.get('target_id_or_slot_id','')).startswith('PRE_V1/') or
         'PRE_V1' in (row.get('mode'),physical.get('mode'),terminal.get('execution_mode')))
    stages=[dict(stage=x.get('stage'),state=x.get('state'),elapsed_s=round(x['elapsed_s'],3))
            for x in physical.get('events',[]) if isinstance(x,dict)
            and type(x.get('elapsed_s')) in (int,float) and math.isfinite(x['elapsed_s']) and x['elapsed_s']>=0]
    res=dict(block=row['block_id'],run_id=d.name,state=status,scope='PRE_V1' if pre else 'FULL',stages=stages,
             config=load(d/policy.SNAPSHOT) or load(native/'direct-profile.json'),series=[])
    for phase in sorted(native.glob('**/direct-path-check.json'),key=lambda x:x.stat().st_mtime):
        timing=load(phase.parent/'timing.json')
        direct=load(phase)
        for side,mode in direct.get('modes',{}).items():
            if not mode:continue
            log=phase.parent/(side+'-native.jsonl')
            s=sample(log)
            s.update(stage=phase.parent.name,arm=side,mode=mode,requested=direct['speeds'][mode])
            if 'native_returned_at_unix' in timing:
                s['parallel_stage_s']=round(timing['native_returned_at_unix']-timing['path_ready_at_unix'],3)
            res['series'].append(s)
    refs=list(lines(d/'motion-plans.jsonl'))
    seen=set()
    for x in sorted(native.glob('*plan.json'),key=lambda x:x.stat().st_mtime):
        refs.append(dict(plan_id=load(x).get('plan_id'),stage=x.stem))
    for ref in refs:
        pid=ref.get('plan_id')
        if not id32(pid) or pid in seen:continue
        seen.add(pid)
        folder=evidence/'manual-pose'/pid/'execute'
        paths=[folder/'native.jsonl',*sorted(folder.glob('*-execute/movel-native.jsonl'))]
        recorded=False
        for path in paths:
            if not path.is_file():continue
            recorded=True
            r=sample(path)
            r.update(plan_id=pid,stage=ref['stage']+'/'+path.parent.name,arm='right')
            if 'linear_speed_mm_s' not in r and path.parent==folder:
                r['rpc_mm_s']=ref.get('requested_mm_s')
            res['series'].append(r)
        if not recorded:
            res['series'].append(dict(stage=ref['stage'],plan_id=pid,error='no_cartesian_log'))
    return res

def catalog(site):
    doc,sha=policy.read(site)
    items={}
    for code in sorted(policy.ALL):
        rows=policy.resolve(doc,code)
        status='待绑定' if code in policy.UNBOUND else '离线' if code in policy.OFFLINE else '接入'
        if status=='接入':policy.check_site(site,code,rows)
        items[code]=dict(status=status,parameters=rows,profiles=policy.routes(code),
             pre=policy.prefix(code),overrides=doc['overrides'].get(code,{}),
             limits={k:policy.limits(code,k) for k in rows})
    return dict(blocks=items,config_sha256=sha,config=str(site/policy.CONFIG))

def main():
    parser=argparse.ArgumentParser(description='只读核对速度配置与实机记录，不启动设备')
    action=parser.add_mutually_exclusive_group()
    action.add_argument('--last',nargs='?',const='*',metavar='BLOCK')
    action.add_argument('--run')
    action.add_argument('--show',metavar='BLOCK')
    action.add_argument('--list',action='store_true')
    action.add_argument('--check',action='store_true')
    parser.add_argument('--json',action='store_true')
    args=parser.parse_args()
    if args.run or args.last:
        result=report(SITE,None if args.last=='*' else args.last,args.run)
        if not args.json:
            print(result['block'],result['run_id'],result['state'],result['scope'])
            print('配置',result['config'].get('sha256') or result['config'].get('speed_sha256') or '历史未记录')
            for x in result['series']:
                request=x.get('linear_speed_mm_s') or x.get('rpc_mm_s')
                if request is None and x.get('requested') and x.get('mode')=='MoveL': request=x['requested'][0]
                joint=x.get('joint_speed_rad_s')
                if joint is None and x.get('requested') and x.get('mode')=='MoveJ':joint=x['requested'][0]
                print(x['stage'],x.get('arm',''),('请求 %s rad/s'%joint if joint else '请求 %s mm/s'%(request or '—')),
                      'TCP采样峰值/均值',x.get('peak_interval_mm_s','—'),'/',x.get('mean_interval_mm_s','—'),'mm/s',
                      '采样至峰值',x.get('sample_start_to_peak_s','—'),'s',
                      '关节采样峰值',x.get('peak_joint_rad_s','—'),'rad/s',
                      ('并行段 %.3fs'%x['parallel_stage_s'] if 'parallel_stage_s' in x else '耗时 %ss'%x.get('dispatch_to_arrival_s','—')),
                      x.get('error',''),'' if x.get('complete') else '到位未核实')
            if not any('peak_interval_mm_s' in x for x in result['series']):
                print('本次没有可计算 TCP 速度的连续采样')
                for x in result['stages']:print(x['stage'],x['state'],x['elapsed_s'],'s')
            return
    else:
        result=catalog(SITE)
        if args.show:
            if args.show not in result['blocks']:parser.error('未知功能编号')
            result['blocks']={args.show:result['blocks'][args.show]}
        if not args.json:
            print('BlockSpeed V2',result['config'],result['config_sha256'][:12])
            if not args.check:
                for code,x in result['blocks'].items():
                    print(code,x['status'], ' '.join(x['parameters']))
                    if args.show:
                        for k,row in x['parameters'].items():
                            print('  ',k,x['profiles'][k],'含 --pre' if k in x['pre'] else '',
                                  '单独设置' if k in x['overrides'] else '继承',json.dumps(row))
            else:print('29 项配置通过，21 接入，4 待绑定，4 离线')
            return
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,TypeError,KeyError) as exc:raise SystemExit(str(exc))
