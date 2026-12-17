"""Fixed ROS block mappings for the deployed native station runners."""
import hashlib
import json
from pathlib import Path

STRATEGY = 'ros_slot_supervised'
RESET_POSE = 'right/lower_center'
ROWS = json.loads(Path(__file__).with_name('dryer-blocks.json').read_text())
BLOCKS = {r['ros_code']: dict(r, family='dryer',
          revision='DRYER_SHARED_V1.6.1_20261202_ADAPTIVE_IK') for r in ROWS}
for code, pose, stage, revision in (
    ('RAWU0-06', RESET_POSE, 'LOWER_CENTER', 'RIGHT_LOWER_CENTER_RESET_V1'),
    ('RAWU0-07', 'right/center', 'CENTER', 'RIGHT_CENTER_DIRECT_RESET_V1'),
):
    BLOCKS[code] = dict(ros_code=code, native_code='A'+code[1:], action='U', slot=0,
                        family='reset', revision=revision, pose_id=pose,
                        stage_prefix=stage, terminal_state=stage+'_REACHED')

DIRECTORIES = dict(dryer='experiments/dryer-slot-probe-20261201')
SHARED = {
    'slot_parameters.json': '918d2ab4c5a68d1f4778fcba4b5f56811cc078d73cfbd7868be1d01a20e80015',
    'slot_motion.py': 'f3093eb5441f520eb3ec6b4bc2a4eb7b0679f639b484266d5331162e9ea30422',
    'withdraw_flow': '809d282d06d2e2e6dc2f8a57e5379d438de1137b335b7be65edfc2731c70eba7',
}
PINS = {
    'dryer': {**SHARED, 'dryer_actions.py':'c9d51cb6b5ed1f953ddd3e7fdc1df9a6814a409528e3faa48a023d8c03a6d2d1'},
}

SLOT2_PATH_REVISION = 'DRYER_SLOT2_FIXED_TRANSIT_V3_2'
from direct_routes import DIRECT_ROUTES

for code, route in DIRECT_ROUTES.items():
    BLOCKS[code] = dict(ros_code=code, native_code='A'+code[1:], family='dual_transfer',
                        action='U', slot=0, revision=route['revision'],
                        terminal_state=route['terminal_state'], title=route['title'],
                        stage_labels=[label for label,_ in route['stages']])


BLOCKS.update({'RA0F0': {'action': 'F',
           'epic_id': 1,
           'family': 'scale_v3',
           'native_code': 'AA0F0',
           'revision': 'A0F0_LOWER_CENTER_V3.2',
           'ros_code': 'RA0F0',
           'slot': 0,
           'station': 'A0',
           'terminal_state': 'HOLD_LOWER_CENTER'},
 'RA0P0': {'action': 'P',
           'epic_id': 9,
           'family': 'scale_v3',
           'native_code': 'AA0P0',
           'revision': 'A0P0_LOWER_CENTER_V3.2',
           'ros_code': 'RA0P0',
           'slot': 0,
           'station': 'A0',
           'terminal_state': 'COMPLETED'}})
BLOCKS.update({'RC0F0': {'action': 'F',
           'epic_id': 10,
           'family': 'scale_v3',
           'native_code': 'AC0F0',
           'revision': 'C0F0_LOWER_CENTER_V3.2',
           'ros_code': 'RC0F0',
           'slot': 0,
           'station': 'C0',
           'terminal_state': 'HOLD_LOWER_CENTER'},
 'RC0P0': {'action': 'P',
           'epic_id': 8,
           'family': 'scale_v3',
           'native_code': 'AC0P0',
           'revision': 'C0P0_LOWER_CENTER_V3.2',
           'ros_code': 'RC0P0',
           'slot': 0,
           'station': 'C0',
           'terminal_state': 'COMPLETED'},
 'RU0F0': {'action': 'F',
           'epic_id': 12,
           'family': 'u0',
           'native_code': 'AU0F0',
           'revision': 'U0_CONCRETE_FETCH_V1_1',
           'ros_code': 'RU0F0',
           'slot': 0,
           'terminal_state': 'U0_FETCH_COMPLETED'}})
# Current D mapping is common to the ROS adapter and the worker.
for column, route, slot in ((1,'LEFT_DIAGONAL',1),(2,'STANDARD',6)):
    for action, epic_id in (('F',11 if column==1 else 2), ('P',2)):
        code = f'RD{column}{action}0'
        native = 'A' + code[1:]
        BLOCKS[code] = dict(ros_code=code, native_code=native, action=action, family='dmp_v2',
                            revision=native+('_V2.3' if code=='RD2F0' else '_V2.2' if column==2 else '_V2.1'), motion_slot=slot, slot=0, route=route,
                            epic_id=epic_id, terminal_state='HOLD_LOWER_CENTER' if action=='F' else 'COMPLETED')


def alias(code):
    return 'ros-slot-' + code + ('-v2.3' if code=='RD2F0' else '-v2.2' if code.startswith('RD2') else '-v2.1' if code.startswith('RD') else '')


def execution_alias(row):
    return alias(row['ros_code'])


def execution_row(job):
    code = job.get('demo_id')
    row = BLOCKS.get(code, {})
    if row.get('family')=='dmp_v2' and job.get('alias')!=alias(code):
        return {}
    return row


def resolve(goal):
    code = goal.get('block_id')
    row = BLOCKS.get(code)
    if not row:
        raise ValueError('UNKNOWN_SLOT_BLOCK')
    if goal.get('expected_profile_revision') != row['revision']:
        raise ValueError('PROFILE_REVISION_MISMATCH')
    if not isinstance(goal.get('request_id'), str) or not 1 <= len(goal['request_id']) <= 128:
        raise ValueError('REQUEST_ID_REQUIRED')
    if goal.get('onsite_observer_confirmed') is not True or goal.get('prepared_environment_confirmed') is not True:
        raise PermissionError('INVALID_OR_UNCONFIRMED_GOAL')
    target=goal.get('target_id_or_slot_id','')
    if target=='PRE_V1/'+str(row['slot']):
        if row['family'] not in ('dryer','scale_v3','u0','dmp_v2') or goal.get('payload_session_id',''):
            raise ValueError('PRE_ONLY_UNSUPPORTED')
        row=dict(row,mode='PRE_V1')
    elif target not in ('', str(row['slot'])):
        raise ValueError('SLOT_MISMATCH')
    sid = goal.get('payload_session_id','')
    if row['family'] == 'dual_transfer' and sid:
        raise ValueError('DUAL_TRANSFER_REQUIRES_EMPTY_HANDS')
    if row['family'] in ('dmp_v2','scale_v3') and sid:
        raise ValueError('CANDIDATE_PAYLOAD_SESSION_MUST_BE_EMPTY')
    if row['family'] not in ('dryer','dmp_v2','scale_v3') and row['action']=='P' and not sid:
        raise ValueError('PAYLOAD_SESSION_REQUIRED')
    if row['family']=='dmp' and row['action']=='F' and sid:
        raise ValueError('FETCH_REQUIRES_EMPTY_HAND')
    return row


CURRENT = {'dmp_v2': ('experiments/dmp-tcp15-1214',
            {'dmp_actions.py': 'a3b36c70d45f63312c11a959ca23c25a7bc24c8f6a8eca398da798a31d40787d',
             'epic_id3.py': '25291977f9a0d3893c22be73a1d5b497e615e98d02e4c338d5baca0f428a839c',
             'id11_profile.py': '923fe557700eadcfc45472f74ba61c935a7988233db0dbdd0fa2d0d9103f1fcd',
             'pregrasp.py': 'b4b48c9c375f1df15394ab1fdd5a84f3d3f541d6192085c14de17ada6f8eae56',
             'slot_motion.py': 'f3093eb5441f520eb3ec6b4bc2a4eb7b0679f639b484266d5331162e9ea30422',
             'slot_parameters.json': '918d2ab4c5a68d1f4778fcba4b5f56811cc078d73cfbd7868be1d01a20e80015',
             'slot_parameters.py': 'c2205598eb35c099e5aabf2088ff4d8620a08e1c03616a101be97f8c1bd6be4d',
             'withdraw_flow_tcp': 'a7392ef33ecd928c7c777ee6208621908e177859d30a1d5b4e36ee5627bcfaf2'}),
 'dryer': ('experiments/b-tcp15-1214',
           {'dryer_actions.py': '38994e65c01ca9e4e8fa82e8252e9fb2f8be14a1deeaa694d9dec7ee414675a3',
            'pregrasp.py': 'b4b48c9c375f1df15394ab1fdd5a84f3d3f541d6192085c14de17ada6f8eae56',
            'slot_motion.py': '00f33a8160369dc8ac0cc70fae98ce092900ee575e26282b56468ff3d0dbf029',
            'slot_parameters.json': '918d2ab4c5a68d1f4778fcba4b5f56811cc078d73cfbd7868be1d01a20e80015',
            'slot_parameters.py': '2421dba2bbb9b11af39ccb8726ea09af5f3bc919d4f52c829fbbfa727df8c81f',
            'withdraw_flow_tcp': 'a7392ef33ecd928c7c777ee6208621908e177859d30a1d5b4e36ee5627bcfaf2'}),
 'dryer2': ('experiments/b2-tcp15-1214',
            {'dryer_actions.py': '38994e65c01ca9e4e8fa82e8252e9fb2f8be14a1deeaa694d9dec7ee414675a3',
             'pregrasp.py': 'b4b48c9c375f1df15394ab1fdd5a84f3d3f541d6192085c14de17ada6f8eae56',
             'slot_motion.py': '00f33a8160369dc8ac0cc70fae98ce092900ee575e26282b56468ff3d0dbf029',
             'slot_parameters.json': '35569992599f272c9c43ef45b74af76e8af4dcb215e4fa4903a2c92ac45d4a49',
             'slot_parameters.py': '2421dba2bbb9b11af39ccb8726ea09af5f3bc919d4f52c829fbbfa727df8c81f',
             'withdraw_flow_tcp': 'a7392ef33ecd928c7c777ee6208621908e177859d30a1d5b4e36ee5627bcfaf2'})}

def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def runner_directory(site, row):
    key = row['family']
    if key == 'dryer' and row['slot'] == 2:
        key = 'dryer2'
    if key in ('reset','u0','scale_v3'):
        directory, pins = DIRECTORIES['dryer'], PINS['dryer']
    else:
        directory, pins = CURRENT[key]
    directory = Path(site)/directory
    for name, expected in pins.items():
        if _digest(directory/name) != expected:
            raise RuntimeError('SLOT_RUNTIME_INPUT_CHANGED: '+name)
    if key in ('dryer','dryer2'):
        for name,expected in {'dryer_v2.py': '554e69c0343e06048a6ce877eee6b2df4f2a77dba9cf4b7e730c020a7fcc678d', 'dryer_proof.py': '5f28a54097ca8e6c53aa54beab3088d8ca6a3f9b61e3555c4f48c7ddff93947f'}.items():
            if _digest(Path(site)/'ros/current/robot-runtime/backend'/name)!=expected:
                raise RuntimeError('SLOT_RUNTIME_INPUT_CHANGED: '+name)
    return directory
