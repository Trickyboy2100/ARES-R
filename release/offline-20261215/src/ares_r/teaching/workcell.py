"""V/W commissioning calculations. All poses are TCP poses unless explicitly marked tip."""
import math

import numpy as np

from ares_r.offset_version_store import digest, vector6
from . import geometry as geo
from .workflows import ALL as FLOWS


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def repeat_session(s, version, now, new_id):
    """Fork a fresh validation journal. Never inherit observation, plan or success."""
    v=next((x for x in s['versions'] if x['id']==version),None)
    require(v is not None, '找不到原始示教版本')
    content={k:v[k] for k in ('schema','reference','offsets','units','execution_bound')}
    require(digest(content)==version,'版本内容已变化')
    ref=v['reference']
    require(ref['session']==s['id'] and ref['code']==s['code'] and ref['flow']==s['flow'],
            '版本与工位或步骤不一致')
    require(ref['complete'], '请选用步骤完整的版本')
    pts=v['offsets']['points']
    for step in FLOWS[s['code']]['steps']:
        if step['frame'] in ('SCAN','CHECK'):
            continue
        row=pts.get(step['key'],{})
        require(row.get('frame')==step['frame'] and row.get('arm')==step['arm'],'版本缺点或坐标系错误')
        vector6(row['pose'])
    return dict(id=new_id,code=s['code'],mode=ref['source'],axis=ref['axis'],
                name='复验 · '+v['name'],revision=0,updated=now,cursor=0,
                calibration=ref['calibration'],flow=ref['flow'],state='ACTIVE',
                anchor=None,points=pts,samples={},confirmed=[],plans={},versions=[],
                brush_tcp=v['offsets'].get('brush_tcp'),measured={},
                trial=dict(parent=s['id'],version=version,original_anchor=ref.get('anchor_body'),
                           openings={e['key']:e.get('opening_pct') for e in v['offsets']['confirmations']}))


def reuse_key(s, key):
    if s['code']!='RW0P0' or not key.endswith('2'):
        return None
    original=key[:-1]+'1'
    if original in s['points'] and s['points'][original]['frame']=='D':
        return original
    return None


def suggest(s, key, b):
    """Generate an editable D-frame candidate using the measured frame and the taught seat offset."""
    if s['code']=='RV0P0':
        if key in ('pre','align','seat'):
            seat=vector6(b.get('seat',s.get('guide',{}).get('seat',[0]*6)))
            lead=b.get('lead_mm',s.get('guide',{}).get('lead_mm'))
            rise=b.get('rise_mm',s.get('guide',{}).get('rise_mm'))
            require(type(lead) in (float,int) and math.isfinite(lead) and lead>0,
                    '后退量须为正数')
            require(type(rise) in (float,int) and 10<=rise<=20,'此 V 对高方案抬高量为 10 至 20 mm')
            s['guide']=dict(lead_mm=lead,rise_mm=rise,seat=seat)
            if key=='seat':
                return seat,'SEAT_OFFSET'
            aligned=geo.project(seat,[0,0,-lead,0,0,0])
            if key=='align':
                return aligned,'ALIGN'
            raised=geo.project(s['anchor'],aligned)
            raised[2]+=rise
            return geo.relative(s['anchor'],raised),'RAISED_APPROACH'
        if key=='turn':
            angle=b.get('angle')
            require(angle in (-90,90),'请选择转腕方向')
            return geo.project(s['points']['clear']['pose'],[0,0,0,0,0,angle]),'WRIST_'+str(angle)
    source=reuse_key(s,key)
    require(source,'当前步骤没有可复用的对应点')
    return list(s['points'][source]['pose']),'COPY_'+source


def compare(s, step, target, measured, source):
    error=geo.distance(target,measured)
    return dict(arm=step['arm'],stage=step['stage'],target=target,actual=measured,source=source,
                anchor_revision=s['anchor_revision'],delta_body_mm=[y-x for x,y in zip(target[:3],measured[:3])],
                **error)


def diagnostics(s,points):
    """Quantities for operator review. Distinguish derived geometry from observations."""
    metrics={}
    tips={}
    def pair(label,a,b):
        if a in points and b in points:
            metrics[label]=geo.distance(points[a],points[b])
    if s['code']=='RV0P0':
        pair('放置行程','align','seat')
        pair('松爪后净空段','seat','clear')
        pair('转腕期间 TCP 变化','clear','turn')
        pair('推入行程','push_start','push_end')
        for k in ('pre','align','seat'):
            if k in points and s['axis']!='unknown':
                r=geo.matrix(points[k])[:3,:3]
                metrics[{'pre':'预放置','align':'对高','seat':'落座'}[k]+'长轴倾角']={
                    'deg':abs(math.degrees(math.asin(np.clip(r[2,'XYZ'.index(s['axis'])],-1,1))))}
    if s['code']=='RV0F0':
        for k,label in [('pre','预抓'),('grasp','夹持'),('carry','持物收臂')]:
            pair(label+'左右 TCP 间距','right_'+k,'left_'+k)
    if s['code']=='RW0P0':
        pair('交接两侧 TCP 间距','give','receive')
        pair('两次取刷点差异','brush_pick1','brush_pick2')
        pair('两次落座点差异','seat1','seat2')
        for suffix in ('1','2'):
            for key in ('push_start','push_end'):
                name=key+suffix
                if s.get('brush_tcp') and name in points:
                    tips[name]=geo.project(points[name],s['brush_tcp'])
            start,end='push_start'+suffix,'push_end'+suffix
            if end in tips and start in tips:
                metrics['第'+suffix+'次刷端行程']=geo.distance(tips[start],tips[end])
    actual={k:v['actual'] for k,v in s.get('measured',{}).items()}
    for a,b,name in [('right_grasp','left_grasp','双臂配对偏差'),('give','receive','交接配对偏差')]:
        if a in actual and b in actual:
            metrics[name]=geo.distance(geo.relative(points[a],points[b]),geo.relative(actual[a],actual[b]))
    return dict(metrics=metrics,tips=tips)


def report(s):
    """Group substeps into the R14 stage vocabulary without promoting operator records."""
    confirmations={x['key']:x for x in s['confirmed']}
    grouped={}
    for step in FLOWS[s['code']]['steps']:
        row=grouped.setdefault(step['stage'],dict(stage=step['stage'],steps=0,recorded=0,errors=[]))
        row['steps']+=1
        if step['key'] in confirmations:
            row['recorded']+=1
        value=s.get('measured',{}).get(step['key'])
        if value:
            row['errors'].append(value)
    for row in grouped.values():
        errors=row.pop('errors')
        row['state']=('RECORDED' if row['recorded']==row['steps'] else
                      'PARTIAL' if row['recorded'] or errors else 'PENDING')
        row['measurements']=len(errors)
        if errors:
            row['max_mm']=max(e['mm'] for e in errors)
            row['max_deg']=max(e['deg'] for e in errors)
    return list(grouped.values())

