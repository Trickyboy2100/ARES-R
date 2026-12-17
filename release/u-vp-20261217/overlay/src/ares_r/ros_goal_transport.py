"""Correlate a single ROS goal with its canonical backend run."""

from http.client import HTTPException
import time


READ_ERRORS = (HTTPException, OSError, RuntimeError, ValueError)
TERMINAL = {'SUCCEEDED','FAULT','STOPPED','RECOVERY_REQUIRED'}


# Success is a business endpoint, not the generic ROS action state. Kept
# dependency-free for clients that do not import the robot runtime. Tested
# against both action and backend catalogs on every replay.
SUCCESS_STATES = {
    'RV0P0': 'V0_PLACE_PUSH_RETRACTED',
    'RAWU0-06': 'LOWER_CENTER_REACHED',
    'RAWU0-07': 'CENTER_REACHED',
    'RAWU0-08': 'DUAL_STOW_COMPLETED',
    'RAWU0-09': 'DUAL_TRANSFER_RECOVERY_COMPLETED',
    **{'RU0F'+str(n): 'U0_FETCH_COMPLETED' for n in range(4)},
}
for _location, _slot in (('A0',0), ('C0',0), ('D1',0), ('D2',0),
                         ('B1',1), ('B2',2), ('B3',3), ('B1',4), ('B2',5), ('B3',6)):
    SUCCESS_STATES[f'R{_location}F{_slot}'] = 'HOLD_LOWER_CENTER'
    SUCCESS_STATES[f'R{_location}P{_slot}'] = 'COMPLETED'


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _check_reply(job):
    if not isinstance(job, dict) or not _text(job.get('state')):
        raise RuntimeError('INVALID_SLOT_REPLY')
    if not _text(job.get('run_id')) or job['run_id'] != job['run_id'].strip():
        raise RuntimeError('MISSING_SLOT_RUN_ID')
    return job


def _identity(frame, goal, run_id):
    expected = {'request_id': goal['request_id'], 'run_id': run_id,
                'block_id': goal['block_id'], 'demo_id': goal['block_id']}
    for field in ('expected_profile_revision', 'target_id_or_slot_id'):
        if field in goal:
            expected[field] = goal[field]
    for key, value in expected.items():
        if key in frame and frame[key] != value:
            raise RuntimeError('SLOT_BINDING_CHANGED: ' + key)
    if 'goal_binding' in frame:
        fields = ('block_id','expected_profile_revision','target_id_or_slot_id','payload_session_id')
        if frame['goal_binding'] != {k: goal.get(k, '') for k in fields}:
            raise RuntimeError('GOAL_BINDING_CHANGED')


def _validate_frame(job, goal, run_id):
    """Validate the entire snapshot before exposing even the first milestone."""
    _identity(job, goal, run_id)
    state = job['state']
    if state not in TERMINAL and state not in ('PREPARING','QUEUED','RUNNING','STOPPING','STARTING'):
        raise RuntimeError('INVALID_SLOT_STATE')
    if not isinstance(job.get('stage',''),str) or not _text(job.get('payload_state','UNKNOWN')):
        raise RuntimeError('INVALID_SLOT_STATUS')
    events = job.get('slot_events', [])
    if not isinstance(events, list):
        raise RuntimeError('INVALID_SLOT_EVENTS')
    for event in events:
        if not isinstance(event,dict) or not all(_text(event.get(k)) for k in ('stage','state','payload_state')):
            raise RuntimeError('INVALID_SLOT_EVENT')
        _identity(event, goal, run_id)
        if event['state'] == 'SUCCEEDED' and state != 'SUCCEEDED':
            raise RuntimeError('SLOT_EVENT_STATE_CONFLICT')
    proof = job.get('result')
    if state not in TERMINAL:
        if 'terminal_state' in job or job.get('success') is not None:
            raise RuntimeError('PREMATURE_SLOT_TERMINAL')
        if proof is not None and proof != {}:
            raise RuntimeError('PREMATURE_SLOT_RESULT')
        return None
    if not isinstance(proof,dict) or not proof:
        raise RuntimeError('TERMINAL_PROOF_UNAVAILABLE')
    _identity(proof, goal, run_id)
    success = proof.get('success')
    if type(success) is not bool or success != (state == 'SUCCEEDED'):
        raise RuntimeError('TERMINAL_SUCCESS_CONFLICT')
    expected = SUCCESS_STATES.get(goal['block_id']) if success else state
    pre=str(goal.get('target_id_or_slot_id','')).startswith('PRE_V1/')
    if pre and success:
        expected='PREGRASP_REACHED' if goal['block_id'][3]=='F' else 'PREPLACE_REACHED'
        payload='GRIPPER_OPEN_CONFIRMED' if goal['block_id'][3]=='F' else 'HELD_CONFIRMED'
        if (proof.get('mode')!='PRE_V1' or proof.get('transport_handoff_ready') is not False
                or proof.get('payload_state')!=payload or proof.get('request_id')!=goal['request_id']
                or proof.get('run_id')!=run_id or proof.get('block_id')!=goal['block_id']):
            raise RuntimeError('PRE_ONLY_PROOF_INVALID')
    if not expected or proof.get('terminal_state') != expected:
        raise RuntimeError('TERMINAL_STATE_CONFLICT')
    ok_codes={'BLOCK_COMPLETED','PREGRASP_REACHED','PREPLACE_REACHED'}
    if (not _text(proof.get('code')) or (success and proof['code']!=(expected if pre else 'BLOCK_COMPLETED'))
            or (not success and proof['code'] in ok_codes)):
        raise RuntimeError('TERMINAL_CODE_CONFLICT')
    if 'state' in proof and proof['state'] not in (state,expected):
        raise RuntimeError('TERMINAL_STATE_CONFLICT')
    for field in ('success','terminal_state','code'):
        if field in job and (type(job[field]) is not type(proof[field]) or job[field]!=proof[field]):
            raise RuntimeError('TERMINAL_FIELD_CONFLICT: ' + field)
    if not isinstance(proof.get('recovery',{}),dict):
        raise RuntimeError('INVALID_RECOVERY')
    release = proof.get('recovery', {}).get('entry_release')
    if release is not None and not _text(release):
        raise RuntimeError('INVALID_ENTRY_RELEASE')
    if success and release not in (None, 'READY', 'RELEASED', 'PENDING'):
        raise RuntimeError('SLOT_ENTRY_RELEASE_UNVERIFIED')
    for field in ('payload_state','payload_session_id','evidence_uri'):
        if field in proof and not isinstance(proof[field],str):
            raise RuntimeError('INVALID_RESULT_FIELD: ' + field)
    return proof


def _read_with_retry(call, method, argument, *, sleep):
    """Retry a read only. Mutation calls are handled by their caller."""
    for attempt in range(3):
        try:
            return _check_reply(call(method,argument))
        except READ_ERRORS:
            if attempt == 2:
                raise
            sleep(.25)


def run_goal(goal, target, call, *, cancelled, feedback, sleep=time.sleep, clock=time.monotonic):
    request_id=goal['request_id']
    run_id=''
    attempted=False
    last_confirmed=None
    release_confirmed=False
    try:
        if cancelled():
            return dict(success=False,code='CANCELLED_BEFORE_DISPATCH',terminal_state='STOPPED',
                        request_id=request_id)
        attempted=True
        try:
            job=call('demo_console_start',dict(goal,alias=target,authorization='RUN '+target))
            _check_reply(job)
        except READ_ERRORS as start_error:
            job=_read_with_retry(call,'slot_lookup_request',request_id,sleep=sleep)
            binding=('block_id','expected_profile_revision','target_id_or_slot_id','payload_session_id')
            expected={key:goal.get(key,'') for key in binding}
            if job.get('goal_binding')!=expected or not job.get('run_id'):
                raise RuntimeError(f'{job.get("state","UNKNOWN")}: {start_error}') from start_error
            _check_reply(job)
        _identity(job, goal, job['run_id'])
        run_id=job['run_id']
        stop_requested=False
        started=clock()
        cursor=0
        previous=None
        pending_release_since=None
        stop_error=None
        while True:
            if job.get('run_id')!=run_id:
                raise RuntimeError('RUN_BINDING_CHANGED')
            result=_validate_frame(job,goal,run_id)
            if pending_release_since is not None and (not result or job['state'] != pending_state):
                raise RuntimeError('TERMINAL_STATE_REGRESSED')
            elapsed=clock()-started
            # A fully validated pending frame may contain the last real
            # milestone. Preserve it even if the next status read fails.
            events=job.get('slot_events',[])
            for event in events[cursor:]:
                if event['state']=='CONFIRMED':
                    if event['stage']=='GRIPPER_RELEASE_CONFIRMED':
                        release_confirmed=True
                    last_confirmed={key:event.get(key) for key in ('stage','payload_state','sequence','evidence')}
                feedback(dict(run_id=run_id,stage=event['stage'],state=event['state'],
                              payload_state=event['payload_state'],elapsed_s=elapsed))
            cursor=max(cursor,len(events))
            if result and result.get('recovery',{}).get('entry_release')=='PENDING':
                if pending_release_since is None:
                    pending_release_since=clock()
                    pending_state=job['state']
                if clock()-pending_release_since<10:
                    sleep(.25)
                    job=_read_with_retry(call,'slot_run_status',run_id,sleep=sleep)
                    continue
                if result['success']:
                    raise RuntimeError('SLOT_ENTRY_RELEASE_UNVERIFIED')
            key=(job.get('stage',''),job['state'],job.get('payload_state','UNKNOWN'))
            if key!=previous:
                feedback(dict(run_id=run_id,stage=key[0],state=key[1],
                              payload_state=key[2],elapsed_s=elapsed))
                previous=key
            if result is not None:
                return dict(result,run_id=run_id,request_id=request_id,block_id=goal['block_id'])
            if (cancelled() or elapsed>510) and not stop_requested:
                stop_requested=True
                try:
                    call('slot_run_stop',run_id)
                except READ_ERRORS as error:
                    stop_error=str(error)
                    stop_recheck_until=clock()+10
            if stop_error and clock()>=stop_recheck_until:
                raise RuntimeError('SLOT_STOP_RESULT_UNVERIFIED: '+stop_error)
            if elapsed>555:
                raise TimeoutError('SLOT_STOP_RESULT_UNVERIFIED')
            sleep(.25)
            job=_read_with_retry(call,'slot_run_status',run_id,sleep=sleep)
    except READ_ERRORS + (KeyError,TypeError,AttributeError) as error:
        return dict(success=False,code=('TERMINAL_PROOF_UNAVAILABLE' if str(error)=='TERMINAL_PROOF_UNAVAILABLE'
                       else 'BACKEND_START_OR_RESULT_UNCERTAIN' if attempted else str(error)),
                    terminal_state='UNCERTAIN' if attempted else 'REJECTED_NO_DISPATCH',
                    run_id=run_id,request_id=request_id,block_id=goal['block_id'],error=str(error),automatic_retry=False,
                    last_confirmed=last_confirmed,release_confirmed=release_confirmed,
                    payload_state='UNCERTAIN')
