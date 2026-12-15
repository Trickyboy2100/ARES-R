"""Synthetic fixtures to exercise every V/W stage without a controller or camera."""
import uuid
from . import geometry as geo
from .workflows import FLOWS


def poses(code):
    # All station points below are expressed in the synthetic detection frame.
    if code=='RV0P0':
        return dict(pre=[0,-15,-50],align=[0,0,-50],seat=[0,0,0],
                    clear=[0,0,-80],turn=[0,0,-80,0,0,90],
                    push_start=[0,0,-65,0,0,90],push_end=[0,0,-15,0,0,90],
                    retreat=[0,0,-100,0,0,90])
    if code=='RV0F0':
        return dict(right_pre=[0,0,-60],left_pre=[-100,0,-60],
                    right_grasp=[0,0,0],left_grasp=[-100,0,0])
    points=dict(pre1=[0,-10,-60],seat1=[0,0,0],brush_pre1=[150,90,-70],
                brush_pick1=[150,90,-10],brush_lift1=[150,60,-10],
                push_start1=[0,0,-150],push_end1=[0,0,-110],
                brush_clear1=[0,0,-190],brush_park1=[150,90,-10])
    return points


def example(call,code):
    if code not in FLOWS:
        raise ValueError('未知工位')
    state={}
    def write(action,**kw):
        nonlocal state
        state=call(dict(id=state.get('id'),revision=state.get('revision'),
                        request_id=uuid.uuid4().hex,action=action,**kw))
    write('create',code=code,mode='offline',axis='X',name='合成示例 · '+FLOWS[code]['name'])
    anchor=[700,-40,1000,-90,0,-90]
    template=poses(code)
    write('bind',pose=anchor)
    for step in FLOWS[code]['steps']:
        k=step['key']
        if k=='brush_pre1':
            write('brush',pose=[0,0,100,0,0,0])
        if step['frame']=='BODY':
            y=25 if k=='give' else -25 if k=='receive' else 150 if step['arm']=='left' else -150
            write('sample',pose=[390,y,1080,-90,0,-90])
        elif step['frame']=='D':
            if k.endswith('2'):
                write('suggest')
            else:
                v=template[k]
                write('sample',pose=geo.project(anchor,v if len(v)==6 else v+[0,0,0]))
        opening={'open':100,'close':40}.get(step['gripper'])
        write('confirm',confirmed=True,note='合成数据，未接设备',opening_pct=opening)
    write('save',name=code+' 合成示例')
    write('trial',version=state['versions'][0]['id'])
    write('bind',pose=[712,-46,1000,-90,0,-85])
    write('confirm',confirmed=True)
    write('simulate')
    return state

