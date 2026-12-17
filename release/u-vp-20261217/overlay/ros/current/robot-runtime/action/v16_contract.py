"""ROS and backend share the same RV0P0 identity. No device dependencies."""
from contracts import BLOCKS, resolve as ordinary

CODE = 'RV0P0'
REV = 'V0_ID16_PLACE_V2_AUTO'
BUILD = 'V0_ID16_V1.3_S70_AUTO_RELEASE'
TERMINAL = 'V0_PLACE_PUSH_RETRACTED'
STAGES = ['V_LIFT70_AND_ABOVE','V_SEAT','V_RELEASE_AND_RETREAT','V_ROTATE_OPEN_PUSHER','V_PUSH_AND_EXIT']
LABELS = ('above','seat','withdraw','align','turn','behind','contact','push','exit')
PATH_LABELS = ('lift70',) + LABELS
GROUPS = {'above': ('lift70', 'above'), 'seat': ('seat',), 'turn': ('withdraw', 'align', 'turn'), 'contact': ('behind', 'contact'), 'push': ('push',), 'exit': ('exit',)}
SPEED = {'lift70': 70, 'above': 70, 'seat': 20, 'withdraw': 50, 'align': 50, 'turn': 50, 'behind': 25, 'contact': 25, 'push': 10, 'exit': 70}
RELEASE_MODE = 'AUTO_AFTER_SEAT'
assert tuple(k for group in GROUPS.values() for k in group)==PATH_LABELS
assert all(all(SPEED[k]==SPEED[name] for k in group) for name,group in GROUPS.items())
LIFT_MM = 70
OPEN_MIN, OPEN_MAX = 990, 1110
ROW = dict(ros_code=CODE, native_code='AV0P0', family='v16', action='P', slot=0,
           epic_id=16, revision=REV, terminal_state=TERMINAL,
           title='V 抗折升降台 · 整块放置及推入')
if CODE in BLOCKS and BLOCKS[CODE] != ROW:
    raise RuntimeError('V16_CODE_CONFLICT')
BLOCKS[CODE] = ROW


def resolve(goal):
    if goal.get('block_id') != CODE:
        return ordinary(goal)
    if goal.get('expected_profile_revision') != REV:
        raise ValueError('PROFILE_REVISION_MISMATCH')
    if not isinstance(goal.get('request_id'), str) or not 1 <= len(goal['request_id']) <= 128:
        raise ValueError('REQUEST_ID_REQUIRED')
    if goal.get('onsite_observer_confirmed') is not True or goal.get('prepared_environment_confirmed') is not True:
        raise PermissionError('INVALID_OR_UNCONFIRMED_GOAL')
    if goal.get('target_id_or_slot_id') != '0' or goal.get('payload_session_id',''):
        raise ValueError('V16_GOAL_MISMATCH')
    return ROW


def validate_result(result, goal, run):
    required = dict(block_id=CODE, request_id=goal['request_id'], run_id=run, runner_build=BUILD,
                    function='AV0P0', state=TERMINAL, success=True, transport_handoff_ready=False,
                    payload_state='RELEASED_CONFIRMED', seat_verified=True, release_mode=RELEASE_MODE,
                    verified_segments=list(PATH_LABELS), release_verified=True,
                    open_turn=True, pusher_open=True, pushed=True, exited=True,
                    steps=STAGES, lift_mm=LIFT_MM, lift_verified=True, wrist_deg=90, retreat_mm=75, push_mm=100)
    if any(type(result.get(k)) != type(v) or result[k] != v for k,v in required.items()):
        raise RuntimeError('V16_TERMINAL_PROOF_INVALID')
    grips=result.get('gripper_arrivals',{})
    if set(grips)!={'RELEASE','V_PUSHER_OPEN'} or result.get('empty_closed'):
        raise RuntimeError('V16_GRIP_SEQUENCE_INVALID')
    for record in grips.values():
        wires=record.get('stable_wire_raw',[])
        if (record.get('status_code')!=1 or len(wires)!=3 or
                not all(type(v) is int and OPEN_MIN<=v<=OPEN_MAX for v in wires)):
            raise RuntimeError('V16_OPEN_PROOF_INVALID')
    if not grips['RELEASE'].get('command_id') or not grips['V_PUSHER_OPEN'].get('command_id') or grips['RELEASE']['command_id']==grips['V_PUSHER_OPEN']['command_id']:
        raise RuntimeError('V16_OPEN_COMMAND_PROOF_INVALID')
    plans = result.get('plans',{})
    if (not result.get('detection_id') or set(plans)!=set(GROUPS)
            or not all(isinstance(v,str) and v for v in plans.values())
            or len(set(plans.values()))!=len(GROUPS)):
        raise RuntimeError('V16_PLAN_PROOF_INVALID')
