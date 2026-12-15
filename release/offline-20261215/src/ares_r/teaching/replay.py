"""Dry-run U/V/W business sequencing. Pure transition model, never a hardware transport."""
from .workflows import ALL as FLOWS
from . import geometry as geo, line


def segments(code):
    """Teaching collects V left/right points separately, execution pairs by phase."""
    steps=FLOWS[code]['steps']
    if code=='RV0F0':
        return [steps[:1],steps[1:3],steps[3:5],steps[5:7]]
    return [[step] for step in steps]


def update(code,key,state):
    left,right=state['left'],state['right']
    if code in line.U:
        if key=='u_close':right='WHOLE'
        if key in ('u_lift','u_carry','u_hold','u_clear') and right!='WHOLE':
            raise ValueError('没有整块持物记录')
    elif code=='RV0P0':
        if key=='release':
            right='EMPTY'
            state['whole']='SUPPORTED'
        elif key=='push_end':
            if state.get('whole')!='SUPPORTED' or right!='EMPTY':
                raise ValueError('试块未落座或夹爪未释放')
            state['whole']='INSERTED'
    elif code=='RV0F0':
        if key=='right_grasp':
            left,right='HALF_2','HALF_1'
        elif key=='right_carry' and (left,right)!=('HALF_2','HALF_1'):
            raise ValueError('双臂夹持不完整')
    else:
        n=key[-1]
        if key in ('seat1','seat2'):
            if right!='HALF_'+n or (n=='2' and (left!='EMPTY' or not state.get('second_ready'))):
                raise ValueError('核对持物、交接和设备就绪')
            right='EMPTY'
            state['piece'+n]='SUPPORTED'
        elif key.startswith('brush_pick'):
            if state['brush']!='PARKED' or right!='EMPTY':
                raise ValueError('右手或刷架被占用')
            state['brush'],right='HELD','BRUSH'
        elif key.startswith('push_end'):
            if right!='BRUSH' or state.get('piece'+n)!='SUPPORTED':
                raise ValueError('缺少刷子或试块')
            state['piece'+n]='INSERTED'
        elif key.startswith('brush_park'):
            if right!='BRUSH' or state.get('piece'+n)!='INSERTED':
                raise ValueError('需核对刷子与试块')
            state['brush'],right='PARKED','EMPTY'
        elif key=='receive':
            if left!='HALF_2' or right!='EMPTY' or state['brush']!='PARKED':
                raise ValueError('交接前需先核对左手持物及刷子归位')
            right=left
        elif key=='separate':
            if (left,right)!=('HALF_2','HALF_2'):
                raise ValueError('尚未共同夹持')
            left='EMPTY'
        elif key=='ready':
            state['second_ready']=True
    state.update(left=left,right=right)


def recovery(key,after):
    if not after:
        return '尚未模拟下发，保留上一步状态，复核起点后再规划本段。'
    if key.startswith('u_'):return line.recovery(key)
    if key in ('receive','give','separate'):
        return '交接中断，分别核对两爪与试块承托，禁止根据单侧结果松开另一侧。'
    if key.startswith(('brush','push')):
        return '先确认刷具或推爪位置、试块和剩余行程，避免重复推入。'
    if key.startswith(('release','seat')):
        return '核对试块是否落座及夹爪是否已松开，避免重复放料。'
    if key in ('right_grasp','right_carry','right_pre'):
        return '双臂动作中断，分别确认停稳、夹持和两侧位置。'
    return '核对设备、实际姿态、持物与停稳情况，禁止自动重发。'


def simulate(s,points,stop=None,failure='before'):
    if not s.get('trial') or not s.get('anchor'):
        raise ValueError('需要复验版本和新的检测基准')
    if failure not in ('before','uncertain'):
        raise ValueError('未知故障类型')
    code=s['code']
    state=dict(left='EMPTY',right='EMPTY') if code in line.U else dict(RV0P0=dict(left='EMPTY',right='WHOLE'),
               RV0F0=dict(left='EMPTY',right='EMPTY'),
               RW0P0=dict(left='HALF_2',right='HALF_1',brush='PARKED'))[code]
    queue=segments(code)
    if stop is not None and not any(stop==x['key'] for group in queue for x in group):
        raise ValueError('无此演练步骤')
    notes=[]
    if code=='RW0P0' and not s.get('brush_tcp'):
        notes.append('未定义刷端坐标，推入仅对照夹爪 TCP。')
    if code=='RV0P0':
        info=geo.review(code,points,s['axis'])
        if s['axis']=='unknown':
            notes.append('没有指定试块长轴，未验证水平。')
        if abs(abs(info['twist_deg'])-90)>1e-4 or info['axis_change_deg']>1e-4:
            notes.append('退出至转腕的相对旋转不等于沿前伸轴转 90°。')
        if s['trial']['openings'].get('turn')!=100:
            notes.append('缺少转腕后全开至 100% 的开度记录。')
    if code=='RV0F0':
        notes.append('两臂按阶段配对，未验证两半是否独立移动、双臂同步或互相净空。')
    rows=[]
    result=dict(kind='OFFLINE_SEQUENCE',version=s['trial']['version'],anchor_revision=s['anchor_revision'],
                motion_sent=False,ik_checked=False,physical_success=None,notes=notes,segments=rows)
    for group in queue:
        key=group[0]['key']
        row=dict(label=' + '.join(x['label'] for x in group),keys=[x['key'] for x in group],
                 stage=group[0]['stage'],before=state.copy(),targets={},observations=[])
        for step in group:
            k=step['key']
            if step['frame'] in ('BODY','D'):
                row['targets'][step['arm']]=points[k]
            if step['check']:
                row['observations'].append(step['check'])
        rows.append(row)
        if stop in row['keys']:
            unknown=failure=='uncertain'
            row.update(state='UNKNOWN' if unknown else 'NOT_SENT',after=None if unknown else state.copy())
            result.update(outcome='INTERRUPTED',recovery=recovery(key,unknown))
            break
        if key=='scan' and code==line.U[0] and not line.approach(s['anchor'])['compatible']:
            row.update(state='NOT_SENT',after=state.copy())
            result.update(outcome='INTERRUPTED',reason='U0_ID12_APPROACH_NOT_OBLIQUE_FORWARD',
                          recovery='ID12 方向超出现用范围，核对检测目标和模板。没有模拟预抓取或持物。')
            break
        update(code,key,state)
        row.update(state='SIMULATED',after=state.copy())
    else:
        result.update(outcome='SIMULATED',final=state)
    return result

