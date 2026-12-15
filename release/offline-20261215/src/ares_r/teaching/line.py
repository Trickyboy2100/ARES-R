"""One specimen across U, V and W. Journal transitions only, never dispatch."""
import math
import time
from itertools import combinations
from . import geometry as geo
from .workflows import ALL

U=('RU0F0','RU0F0-02')
LIFT_MM={U[0]:5,U[1]:15}
NEXT={U[0]:'RV0P0',U[1]:'RV0P0','RV0P0':'RV0F0','RV0F0':'RW0P0'}
HANDOFF={
    'RU0F0':'右臂持稳整块，左臂空手。到达 V 后核对试块长轴和夹持深度。',
    'RU0F0-02':'右臂持稳一块，左臂空手。实际余量以现场复点为准。',
    'RV0P0':'确认两臂已退出并空手，抗折结束，两个半块均已送出。',
    'RV0F0':'确认两臂各持一块且净空。右手先放第一块，左手继续持第二块。',
    'RW0P0':'核对两块均已送入，刷子归位，双臂空手并已退出。'}
BRUSH='刷子'
HALF1='第一半块'
HALF2='第二半块'
EMPTY='空手'
WHOLE='整块'
GRIPS=(EMPTY,WHOLE,HALF1,HALF2,BRUSH,'不确定')


def validate_count(raw, options, s, body):
    count=body.get('expected_count',s.get('expected_count'))
    slot=body.get('slot',s.get('slot',''))
    if type(count) is not int or count not in (1,2,3) or not isinstance(slot,str) or not slot.strip():
        raise ValueError('请填写 U 站位、实际槽位和预期剩余数（1 至 3）')
    s.update(expected_count=count, slot=slot.strip()[:64])
    if not raw:
        raise ValueError('ID14 需要同帧原始回包，不能把一个手填点当成多块')
    data=geo.parse_5700_response(raw)
    if data.object_count!=count or len(options)!=count:
        raise ValueError(f'预期 {count} 块，回包 {data.object_count} 个物体、{len(options)} 个位姿。请核对余量或重拍。')
    for a,b in combinations(options,2):
        if geo.distance(a['body'],b['body'])['mm']<1:
            raise ValueError('同帧中心相距不足 1 mm，可能是重复姿态。请核对模板和槽位。')


def approach(pose):
    x,y,z=geo.matrix(pose)[:3,2]
    down=math.degrees(math.atan2(-z, math.hypot(x,y)))
    yaw=math.degrees(math.atan2(y,x))
    return dict(down=down,azimuth=yaw,compatible=abs(down-45)<=20+1e-9 and abs(yaw)<=45+1e-9)


def reference(s,key):
    anchor=s.get('anchor')
    if not anchor:return None
    if key=='u_pre' and s['code']==U[0]:
        return geo.project(anchor,[0,0,-55,0,0,0])
    if key=='u_grasp':return list(anchor)
    if key=='u_lift':
        start=s.get('measured',{}).get('u_grasp',{}).get('actual')
        if not start and 'u_grasp' in s['points']:
            start=geo.project(anchor,s['points']['u_grasp']['pose'])
        if start:
            p=list(start)
            p[2]+=LIFT_MM[s['code']]
            return p


def expected(s):
    """Expected state from confirmed operator records, with asymmetric V pickup."""
    code=s['code']
    left,right={**dict.fromkeys(U,(EMPTY,EMPTY)),'RV0P0':(EMPTY,WHOLE),
                'RV0F0':(EMPTY,EMPTY),'RW0P0':(HALF2,HALF1)}[code]
    for v in s['confirmed']:
        k=v['key']
        if k=='u_close':right=WHOLE
        elif k in ('release','seat1','seat2','brush_park1','brush_park2'):right=EMPTY
        elif k=='right_grasp':right=HALF1
        elif k=='left_grasp':left=HALF2
        elif k.startswith('brush_pick'):right=BRUSH
        elif k=='receive':right=HALF2
        elif k=='separate':left=EMPTY
    return dict(left=left,right=right)


def recovery(key):
    if key=='scan':return '没有可信的新基准时先重拍，核对工位、ID 和候选行。'
    if key in ('u_grasp','u_close','u_lift','u_carry','u_hold','open','u_pre','u_clear'):
        return '核对试块是否仍在桌上、夹爪实际持物及相邻块。未确认夹稳时不扣减余量，不重复夹取。'
    if key in ('right_grasp','left_grasp','right_carry','left_carry'):
        return '分开核对两臂和两块断面。只有一侧夹稳时，保持记录分离，不记为双臂完成。'
    if key in ('give','receive','separate'):
        return '交接中断，先确认哪只手实际承托第二块。两手共持或读数未知时勿重复松爪。'
    if key in ('ready','seat1','seat2','release','seat'):
        return '确认承托、松爪和设备状态。已落座时勿重复放料。'
    if key.startswith(('push','brush')) or key in ('turn','clear'):
        return '检查刷架、夹持、试块和剩余行程。已推入时不要重复推进。'
    return '核对双臂持物、实际姿态、工装与净空。若基准已变化，重新检测。'


def incident(s,step,b):
    when=b.get('when')
    if when not in ('before','unknown','after') or any(b.get(x) not in GRIPS for x in ('left','right')):
        raise ValueError('请分别核对左右手与中断时机')
    return dict(key=step['key'],stage=step['stage'],at=time.time(),when=when,
                observed={k:b[k] for k in ('left','right')},expected=expected(s),
                note=str(b.get('note',''))[:500],hint=recovery(step['key']))


def details(s,points):
    code=s['code']
    steps=ALL[code]['steps']
    key=steps[s['cursor']]['key'] if s['cursor']<len(steps) else ''
    data=dict(expected=expected(s),next=NEXT.get(code),handoff=HANDOFF[code],
              recovery=recovery(key),alerts=[],motion_sent=False)
    alerts=data['alerts']
    if code in U:
        if s['anchor'] and code==U[0]:
            data['approach']=a=approach(s['anchor'])
            if not a['compatible']:
                alerts.append('方向不符合 ID12 当前执行器。核对模板和目标行，不能按这次检测推断可斜取。')
        if s.get('samples',{}).get(key):
            latest=s['samples'][key][-1]
            data['twist']=twist=latest.get('twist')
            if twist and twist['ambiguous']:alerts.append('存在无法唯一分解滚转的帧，不能据此判定保姿。')
            if twist and code==U[0] and (twist['max_deg'] or 0)>.5:
                alerts.append('已采帧绕 TCP +Z 滚转超过 0.5°。请核对夹持和腕部姿态。')
        if code==U[1] and key in ('u_lift','u_clear','u_carry') and s.get('axis')=='unknown':
            alerts.append('试块长轴未定义，无法比较绕长轴滚转。')
        ref=reference(s,key)
        if ref:data['reference']=ref
        actual={k:v['actual'] for k,v in s.get('measured',{}).items()} if s.get('trial') else points
        if key in actual and ref:data['deviation']=geo.distance(ref,actual[key])
        if 'u_grasp' in actual and 'u_lift' in actual:
            g,l=actual['u_grasp'],actual['u_lift']
            data['lift']=dict(delta=[b-a for a,b in zip(g[:3],l[:3])],angle=geo.distance(g,l)['deg'])
        if code==U[1] and s.get('expected_count') and s['state']=='COMPLETE':
            data['remaining_hint']=s['expected_count']-1
    data['reminders']=[]
    if code=='RV0P0' and key in ('turn','push_start','push_end'):
        data['reminders'].append('推入前核对夹爪全开、夹指方向与试块承托。')
    if key in ('right_carry','left_carry','receive','separate','ready','seat2'):
        data['reminders'].append(recovery(key))
    if key=='left_grasp' and len(s.get('shot',{}).get('options',[]))>1:
        alerts.append('先确认检测的是两个独立半块还是同一半块的不同候选。左臂偏置始终相对已绑定的右侧基准。')
    if code=='RW0P0' and key.startswith('push_') and not s.get('brush_tcp'):
        alerts.append('尚未记录刷端变换。这里只能比较 TCP，不能推断刷端位置。')
    if code=='RW0P0' and key in ('brush_pre2','brush_pick2','brush_park2') and s.get('first_scan'):
        data['reminders'].append('已更换第二块基准。刷架若未随设备一起移动，需独立核对刷位，勿照搬第一块偏置。')
    if s.get('pair') and not all(s['pair'].values()):
        alerts.append('双爪回读不完整，请人工核对两侧持物。')
    if key and steps[s['cursor']]['gripper']=='close':
        arm=steps[s['cursor']]['arm']
        paired=s.get('pair',{}).get(arm) or {}
        if 0 in (s.get('readback',{}).get('raw'),paired.get('raw')):
            alerts.append('闭爪读数为零。先排查空抓，不能凭读数确认持物。')
    if s.get('plan_failure')==key and key:
        alerts.append('本点逆解未通过。可保存示教证据，不能据此判定可达。')
    return data


def review(s, events):
    """Keep earlier interruptions separate from the current revision's outstanding gaps."""
    steps=ALL[s['code']]['steps']
    notices=[]
    for i,confirmed in enumerate(s['confirmed']):
        flags=list(confirmed.get('review',[]))
        if confirmed.get('issue'):
            flags.append(confirmed['issue'])
        requested=confirmed.get('requested_opening_pct')
        reading=confirmed.get('reading') or (confirmed.get('pair') or {}).get(confirmed.get('arm'))
        if requested is not None and reading and abs(requested-reading['pct'])>2:
            flags.append('目标与回读开度差超过 2 个百分点')
        extra=s['quality'][i]['review']
        if flags or extra:
            notices.append(dict(index=i,key=confirmed['key'],label=steps[i]['label'],
                                alerts=list(dict.fromkeys(flags)),sampling=extra))
    incidents=[e['incident'] for e in events if 'incident' in e]
    return dict(id=s['id'],code=s['code'],name=s['name'],state=s['state'],mode=s['mode'],
                cursor=s['cursor'],total=len(steps),pending=s.get('issue'),items=notices,
                incidents=incidents,expected=s['line']['expected'])


def twist_summary(grasp, poses, axis):
    """Swing/twist decomposition by projected quaternion about the initial tool axis."""
    from scipy.spatial.transform import Rotation
    import numpy as np
    reference=geo.matrix(grasp)[:3,:3]
    relative=np.asarray([reference.T@geo.matrix(p)[:3,:3] for p in poses])
    quats=Rotation.from_matrix(relative).as_quat()
    i='XYZ'.index(axis)
    valid=np.hypot(quats[:,i],quats[:,3])>=math.sin(math.radians(2.5))
    angle=2*np.arctan2(np.abs(quats[:,i]),np.abs(quats[:,3]))
    return dict(axis=axis,frames=len(poses),ambiguous=int((~valid).sum()),
                max_deg=float(np.degrees(angle[valid].max())) if valid.any() else None)
