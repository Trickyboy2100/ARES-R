"""Shared ID14 policy for the Action adapter, console and U worker."""
import json
import math
from pathlib import Path

CODE = 'RU0F0'
REV = 'U0_ID14_LEVEL_V2'
BUILD = 'U0_ID14_V2.4_COUNT_S70'
TERMINAL = 'U0_FETCH_COMPLETED'
POSE = 'right/level_at_withdrawal'
HANDOVER = 'right/u0_hold_20261217'
HOLD_MM = (552.8357929229606, -63.72088485834709, 963.0049471434603)
COUNTS = {'RU0F0':None,'RU0F1':1,'RU0F2':2,'RU0F3':3}
STAGES = ['U0_SCAN_ID14','U0_PREGRASP','U0_ADVANCE','U0_CLOSE','U0_LIFT_RETRACT','U0_LEVEL_FORWARD']
PROFILE = dict(revision=REV, enabled=True, epic_command='320,2,14,1,1,0',
               expected_count=None, count_by_code=COUNTS, max_attempts=5, grasp_poses=1,
               preopen_raw=700, force_raw=1000, pre_mm=55, lift_mm=5, retreat_mm=80,
               body_rpy_deg=[-90,0,-90], fixed_hold_body_mm=list(HOLD_MM))


def policy(code):
    count=COUNTS[code]
    fixed=count is not None
    return dict(expected_count=count,terminal_pose=HANDOVER if fixed else POSE,
                title=('U 水泥试块 · %d 块 · 固定持物位'%count if fixed else
                       'U 水泥试块 · 任意正数 · 后撤原位调平'),
                slot=count or 0,native_code='A'+code[1:])


def register(blocks):
    row=blocks[CODE]
    if row['family']!='u0' or row['revision'] not in ('U0_CONCRETE_FETCH_V1_1',REV):
        raise ValueError('U0_CONTRACT_CHANGED')
    for code in COUNTS:
        if code in blocks and blocks[code].get('family')!='u0':
            raise ValueError('U0_CODE_IN_USE '+code)
        blocks[code]=dict(row,**policy(code),ros_code=code,epic_id=14,revision=REV,terminal_state=TERMINAL)


def load_profile(site,code=CODE):
    if json.loads((Path(site)/'config/u0_id14_level_v2.json').read_text())!=PROFILE:
        raise ValueError('U0_PROFILE_CHANGED')
    return dict(PROFILE,block_id=code,expected_count=COUNTS[code],terminal_pose=policy(code)['terminal_pose'])


def validate_result(result,goal,run):
    code=goal['block_id']
    rule=policy(code)
    fields=dict(runner_build=BUILD,grip_command='0x18',continuous_ack=True,
                function=rule['native_code'],terminal_pose=rule['terminal_pose'],
                grip_hold_verified=True,level_verified=True,payload_state='HELD_CONFIRMED',
                run_id=run,request_id=goal['request_id'],block_id=code,state=TERMINAL,success=True,
                expected_count=rule['expected_count'],pose_count=1,transport_handoff_ready=False)
    if any(k not in result or result[k]!=v or type(result[k]) is not type(v) for k,v in fields.items()):
        raise RuntimeError('U0_LEVEL_PROOF_MISSING')
    count=result.get('object_count')
    if type(count) is not int or count<1 or COUNTS[code] not in (None,count):
        raise RuntimeError('U0_COUNT_PROOF_MISMATCH')
    if not result.get('detection_id') or len(set(result.get('plans',[])))!=4:
        raise RuntimeError('U0_INCOMPLETE_SEQUENCE')
    target=result['target_body']
    for i in range(3):
        expected=HOLD_MM[i]/1000 if COUNTS[code] else result['withdrawal_body'][i][3]
        if not math.isclose(target[i][3],expected,abs_tol=1e-9):
            raise RuntimeError('U0_HOLD_TARGET_MISMATCH')
        if not math.isclose(target[i][3],result['actual_body'][i][3],abs_tol=.001):
            raise RuntimeError('U0_HOLD_POSITION_MISMATCH')
