"""Teaching evidence. A waypoint belongs to a path, not to the endpoint fit."""
import time
import numpy as np
from ares_r.offset_version_store import vector6
from . import geometry as geo, line


def valid(ok, msg):
    if not ok:
        raise ValueError(msg)


def bind(s, event, index):
    shot = s['shot']
    options = shot['options']
    valid(type(index) is int and 0 <= index < len(options), '请选择本帧中的一个目标')
    choice = options[index]
    s['anchor'] = event['anchor'] = choice['body']
    s['anchor_revision'] = s['revision'] + 1
    s['detection'] = dict(shot['metadata'], index=index, count=len(options), shot_rev=shot['rev'])
    event.update(index=index, shot_rev=shot['rev'])
    s.pop('issue', None)
    if s.get('previous_anchor'):
        shot['change'] = geo.distance(s['previous_anchor'], s['anchor'])


def scan(s, event, b, observer, epic_id, world):
    valid((event['action']=='scan') == (s['mode']=='site'), '现场会话请使用实际检测')
    if s['anchor']:
        s['previous_anchor'] = s['anchor']
    s['anchor'] = None
    for field in ('detection','simulation','anchor_revision','shot','issue'):
        s.pop(field, None)
    meta = dict(origin='OFFLINE_INPUT', time=event['at'])
    try:
        if s['mode']=='site':
            result = event['scan'] = observer.scan(epic_id)
            raw = result.get('raw')
            valid(result.get('success') and raw, result.get('error') or '没有有效检测回包')
            meta = {k:v for k,v in result.items() if k!='raw'}
            meta.update(origin='EPIC', observed_at=time.time())
        else:
            raw = b.get('raw')
        if raw:
            event['raw'] = raw
            options = geo.candidates(raw, epic_id, world)
        else:
            options = [dict(body=vector6(b.get('pose')))]
        if epic_id==14:
            line.validate_count(raw, options, s, b)
            meta.update(expected_count=s['expected_count'],slot=s['slot'])
        if s['mode']=='site' and meta.get('request_id'):
            ids=s.setdefault('capture_ids',[])
            valid(meta['request_id'] not in ids, '检测返回旧请求号，请重拍')
            ids.append(meta['request_id'])
        s['shot'] = dict(rev=s['revision']+1, metadata=meta, options=options)
        event['options'] = options
        i = b.get('index')
        if epic_id==14:
            event.update(expected_count=s['expected_count'],slot=s['slot'])
        if len(options)>1 and i is None:
            return
        bind(s,event,0 if i is None else i)
    except Exception as exc:
        s['issue'] = event['issue'] = str(exc) or '检测失败'


def grip(s, step, event, observer):
    valid(step['arm'], '请选择有机械臂的步骤')
    s.pop('readback', None)
    try:
        data = event['gripper'] = observer.opening(step['arm'])
        raw = data.get('actual_raw')
        valid(data.get('state')=='SUCCEEDED' and data.get('arm')==step['arm']
              and type(raw) in (float,int) and 0 <= raw <= 1000, data.get('error') or '夹爪读数无效')
        s['readback'] = dict(key=step['key'], arm=step['arm'], raw=raw, pct=raw/10.,
                            at=time.time(), rev=s['revision']+1)
        s.pop('issue',None)
    except Exception as exc:
        s['issue'] = event['issue'] = '夹爪回读失败，请重读或手动记录。'+str(exc)


def waypoint(s, step, event, b, observer):
    valid(step['frame'] in ('D','BODY'), '当前步骤不记录轨迹')
    pending = s.setdefault('path_buffer', [])
    valid(len(pending)<120,'已经记录 120 个途经点，请记录终点或另起一段')
    if s['mode']=='site':
        valid(b.get('onsite') is True and observer, '请确认现场采集')
        try:
            reading = event['snapshot'] = observer.snapshot(step['arm'])
            point = vector6(reading['pose'])
        except Exception as exc:
            s['issue'] = event['issue'] = '轨迹采集中断。'+str(exc)
            return
    else:
        point = vector6(b.get('pose'))
    s.pop('issue',None)
    local = geo.relative(s['anchor'],point) if step['frame']=='D' else point
    row = dict(at=time.time(), body=point, pose=local, rev=s['revision']+1,
               arm=step['arm'], key=step['key'], anchor_revision=s['anchor_revision'])
    pending.append(row)
    event['waypoint']=row


def summarize(path, times, previous, samples):
    info=geo.line(path)
    xyz=np.array(path)[:,:3]
    increments=np.linalg.norm(np.diff(xyz,axis=0),axis=1)
    projected=(xyz-xyz[0])@np.array(info['axis'])
    info['profile']=projected[np.linspace(0,len(path)-1,min(len(path),120),dtype=int)].tolist()
    info.update(length_mm=float(increments.sum()), frames=len(path), start=path[0],
                endpoint=path[-1], angle_change_deg=geo.distance(path[0],path[-1])['deg'])
    # Compare like-for-like starts. Each path is expressed in one anchor revision.
    if previous:
        info['from_previous_mm']=geo.distance(path[0],previous)['mm']
    prior=next((v['line'] for v in samples if v.get('line',{}).get('start')),None)
    if prior:
        info['start_spread_mm']=geo.distance(path[0],prior['start'])['mm']
    if times and len(times)==len(path) and min(np.diff(times))>0:
        info.update(duration_s=times[-1]-times[0], largest_gap_s=float(max(np.diff(times))))
    return info


def fit(rows):
    used=[i for i,r in enumerate(rows) if not r.get('omit')]
    valid(used, '至少保留一个样本。需要全部重采时请从此步重教。')
    result=geo.fit([rows[i]['pose'] for i in used])
    excluded=[used[i] for i in result['excluded']]
    kept=[i for i in used if i not in excluded]
    errors=[geo.distance(r['pose'],result['pose']) for r in rows]
    result.update(count=len(rows), retained=len(kept), errors=errors,
                  omitted=[i for i in range(len(rows)) if i not in used], excluded=excluded,
                  spread_mm=max(errors[i]['mm'] for i in kept),
                  spread_deg=max(errors[i]['deg'] for i in kept))
    return result


def selections(s, step, b, event, observer):
    key,frame=step['key'],step['frame']
    rows=s['samples'].setdefault(key,[])
    action=event['action']
    if action in ('sample','capture'):
        pending=s.get('path_buffer',[])
        times=[]
        if action=='capture':
            try:
                record=event['capture']=observer.capture(step['arm'])
                path=[vector6(record['pose'])]
            except Exception as exc:
                s['issue']=event['issue']='本次采点失败，未覆盖原样本。请重采或重选。'+str(exc)
                s['capture_failed']=key
                s['plans'].pop(key,None)
                return None
        else:
            valid(s['mode']=='offline','现场会话请使用静止采点或手动调整偏置')
            path=b.get('path',[b.get('pose')])
            valid(isinstance(path,list) and 1<=len(path)<=4000,'每段可录入 1 至 4000 个 BODY 点')
            path=[vector6(p) for p in path]
        if pending:
            valid(len(path)==1 and all(v['key']==key and v['arm']==step['arm'] and
                  v['anchor_revision']==s['anchor_revision'] for v in pending), '途经点与本步不一致')
            path=[v['body'] for v in pending]+path
            if action=='capture':
                times=[v['at'] for v in pending]+[time.time()]
            event['waypoint_revs']=[v['rev'] for v in pending]
            s.pop('path_buffer')
        local=[geo.relative(s['anchor'],p) for p in path] if frame=='D' else path
        event.update(body_path=path,relative_path=local,frame=frame,anchor_revision=s['anchor_revision'])
        sample=dict(rev=s['revision']+1,pose=local[-1],body=path[-1],origin=action,at=time.time(),
                    anchor_revision=s['anchor_revision'],arm=step['arm'],frame=frame)
        if action=='capture':
            if record.get('center_distances'):sample['near']=record['center_distances']
            if 'stability' in record:sample['stability']=record['stability']
        if len(path)>1:
            last=next((s['points'][v['key']]['pose'] for v in reversed(s['confirmed'])
                       if v['key'] in s['points'] and s['points'][v['key']]['arm']==step['arm']
                       and s['points'][v['key']]['frame']==frame),None)
            sample['line']=summarize(local,times,last,rows)
        if s['code'] in line.U and key in ('u_lift','u_carry','u_clear') and 'u_grasp' in s['points']:
            axis='Z' if s['code']=='RU0F0' else s['axis']
            if axis in ('X','Y','Z'):
                g=geo.project(s['anchor'],s['points']['u_grasp']['pose'])
                sample['twist']=line.twist_summary(g,path,axis)
        rows.append(sample)
        event['sample']=sample
    valid(rows,'还没有采样')
    i=b.get('index') if action in ('select','omit') else None
    if i is not None or action=='omit':
        valid(type(i) is int and 0<=i<len(rows),'样本不存在')
    if action=='omit':
        rows[i]['omit']=not rows[i].get('omit')
        event.update(index=i,omitted=rows[i]['omit'])
        i=None
    fitted=fit(rows)
    if i is not None:
        valid(not rows[i].get('omit'),'请先恢复该样本')
        return rows[i]['pose'],'SAMPLE_'+str(i+1),fitted
    return fitted['pose'],'FIT',fitted


def evidence(s, steps):
    summary=[]
    for step in steps:
        key=step['key']
        point=s['points'].get(key,{})
        rows=s['samples'].get(key,[])
        fitted=point.get('fit') or {}
        paths=[r['line'] for r in rows if r.get('line') and not r.get('omit')]
        count=fitted.get('retained',len(rows)-len(fitted.get('excluded',[])))
        goal=3 if key.startswith(('push_end','brush_pick','seat')) or key.endswith('_grasp') else 1

        review=[]
        if not s.get('trial') and step['frame'] in ('D','BODY'):
            if not rows and point:review.append('仅计算或手填，尚无实测样本')
            elif count<goal:review.append('建议再采 %d 次'%(goal-count))
            if fitted.get('excluded'):review.append('有离群样本')
            if paths and paths[-1].get('start_spread_mm',0)>50:review.append('与首段起点相距超过 50 mm')
        summary.append(dict(key=key,label=step['label'],stage=step['stage'],arm=step['arm'],
                            frame=step['frame'],count=len(rows),retained=count,recommended=goal,
                            paths=len(paths),review=review))
    return summary


def paired_grips(s, step, event, observer):
    """Two independent reads, no assumption of simultaneity or grasp success."""
    pair={}
    event['readings']={}
    s.pop('issue',None)
    for arm in ('left','right'):
        record={}
        snapshot={'revision':s['revision']}
        grip(snapshot, dict(step,arm=arm),record,observer)
        pair[arm]=snapshot.get('readback')
        event['readings'][arm]=record
    s['pair']=pair
    if not all(pair.values()):
        s['issue']=event['issue']='部分开度未知。核对两只手的实际持物，不能以单侧推断双侧。'
