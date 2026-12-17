"""Narrow recovery gateway for an interrupted job. Never mutate the payload ledger."""
import re
import threading
import uuid

_guard = threading.Lock()
_SETTLED = {'IDLE', 'STOPPED', 'SUCCEEDED', 'FAULT', 'LAST_COMPLETED'}


def status(dispatcher):
    j = dispatcher.slot_query()
    run = j.get('run_id') or ''
    held = j.get('state') == 'RECOVERY_REQUIRED'
    settled = j.get('physical_state') in _SETTLED
    if held and settled and j.get('busy') is True and re.fullmatch('[0-9a-f]{32}', run):
        kind = 'RECOVERY_REQUIRED'
    elif held or j.get('busy') is not False or not settled:
        kind = 'BUSY'
    else:
        kind = 'IDLE'
    return dict(state=kind, run_id=run, block_id=j.get('block_id',''), stage=j.get('stage',''),
                code=j.get('code',''), physical_state=j.get('physical_state',''),
                blocker=j.get('recovery_blocker',''), payload_state=j.get('payload_state','UNKNOWN'))


def _ready(dispatcher, run):
    current = status(dispatcher)
    if current['run_id'] != run:
        raise RuntimeError('TASK_CHANGED_REFRESH_STATUS')
    if current['state'] != 'RECOVERY_REQUIRED':
        raise RuntimeError('NOT_WAITING_FOR_RECOVERY')
    console = dispatcher.demo_console_status()
    if console.get('run_id') != run or console.get('state') != 'RECOVERY_REQUIRED':
        raise RuntimeError('TASK_CHANGED_REFRESH_STATUS')
    if console.get('executing') is not False:
        raise RuntimeError('EXECUTOR_STILL_ACTIVE_USE_STOP_FIRST')
    return current


def _stationary(root, run):
    from ares_r.ros_dual_stop import verify_dual_stop
    token = uuid.uuid4().hex
    directory = root/'worklog/evidence/demo-recovery/manual-stop'/run/token
    directory.mkdir(parents=True)
    proof = verify_dual_stop(root, directory, token)
    failed = [side for side in ('left','right')
              if proof['arms'][side]['state'] != 'STOP_CONFIRMED']
    if failed or proof.get('verified') is not True:
        raise RuntimeError('STOP_UNCONFIRMED '+','.join(failed))
    return proof['evidence_uri']


def release(dispatcher, root, body):
    run = body.get('expected_run_id') if isinstance(body, dict) else None
    if (not isinstance(run,str) or not re.fullmatch('[0-9a-f]{32}',run)
            or body != dict(expected_run_id=run, confirmation='RELEASE_TASK_ONLY')):
        raise ValueError('INVALID_RELEASE_REQUEST')
    if not _guard.acquire(blocking=False):
        raise RuntimeError('RELEASE_IN_PROGRESS')
    try:
        job = _ready(dispatcher, run)
        # Dual transfers already collect this same proof inside slot_console.recover.
        proof = None
        if job['block_id'] not in ('RAWU0-08','RAWU0-09'):
            proof = _stationary(root, run)
            _ready(dispatcher, run)
        # The canonical recovery handler rechecks run ID, child process, physical
        # process, both servo locks and controller health under its own locks.
        result = dispatcher.demo_console_recover(dict(
            expected_run_id=run, confirmation='RESET_FAILED_DEMO'))
        if (result.get('ok') is not True or result.get('state')!='RESET_READY'
                or result.get('auto_resume') is not False or result.get('payload') is not None):
            raise RuntimeError('RELEASE_UNCONFIRMED')
        return dict(ok=True, run_id=run, state='RESET_READY', auto_resume=False,
                    evidence=result.get('evidence'), stop_evidence=proof)
    finally:
        _guard.release()


def handle(handler, root, *, write=False):
    try:
        if not write:
            return handler._json(status(handler.dispatcher))
        if handler.headers.get_content_type()!='application/json':
            return handler._json(dict(error='JSON_REQUIRED'),415)
        return handler._json(release(handler.dispatcher, root, handler._body()))
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        return handler._json(dict(error=str(exc)[:300]),409)
