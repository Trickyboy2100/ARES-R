"""Canonical backend entry points for the ARES-R software motion lock."""
from .base_motion_lock import BaseMotionLock
from ..adapters.amr_http import AmrHttpBase
from ..manipulation.roundtrip_job import canonical_status


def _read_base(adapter):
    result = adapter._request('GET','/robot/status')
    current = result.get('state',{}).get('current',{})
    state = current.get('state')
    if not isinstance(state,str) or not state:
        raise RuntimeError('BASE_STATE_UNAVAILABLE')
    return dict(state=state, description=current.get('description'))


def _stop(backend, adapter):
    with backend._physical_guard:
        if backend._base_running:
            backend._base_cancelled=True
    return adapter.stop()


def _verify_idle(backend, adapter):
    # A previous ARES-R job must finish or be stopped before allowing movement.
    backend.physical_status()
    with backend._physical_guard:
        if backend._base_running or backend._physical_process is not None:
            raise RuntimeError('BASE_UNLOCK_TASK_ACTIVE')
    if backend._console().active() or backend.roundtrip._running(backend.roundtrip._meta()):
        raise RuntimeError('BASE_UNLOCK_TASK_ACTIVE')
    roundtrip=canonical_status(backend.root)
    if roundtrip and roundtrip.get('running'):
        raise RuntimeError('BASE_UNLOCK_TASK_ACTIVE')
    if _read_base(adapter)['state'] != 'IDLE':
        raise RuntimeError('BASE_UNLOCK_CONTROLLER_NOT_IDLE')


def control(backend, body=None):
    lock = BaseMotionLock(backend.root)
    adapter = AmrHttpBase(backend.dispatcher.config['base'], motion_lock=lock)
    body = body or {}
    operation = body.get('operation','status')
    info = {}
    if operation=='lock':
        if body.get('authorization')!='LOCK BASE MOTION':
            raise PermissionError('BASE_LOCK_CONFIRMATION_REQUIRED')
        state = lock.lock_and_stop(lambda:_stop(backend,adapter))
    elif operation=='stop':
        try:
            response = _stop(backend,adapter)
            if not isinstance(response,dict) or not isinstance(response.get('timestamp'),(int,float)):
                raise RuntimeError('BASE_STOP_RESPONSE_UNRECOGNIZED')
            info['stop_result']='CONTROLLER_REPLIED'
        except Exception as error:
            info.update(stop_result='UNCONFIRMED',stop_error=str(error))
        state = lock.status()
    elif operation=='unlock':
        if body.get('authorization')!='UNLOCK BASE MOTION' or body.get('onsite_confirmed') is not True:
            raise PermissionError('BASE_UNLOCK_CONFIRMATION_REQUIRED')
        state = lock.unlock(body.get('expected_revision'),lambda:_verify_idle(backend,adapter))
    elif operation=='status':
        state = lock.status()
    else:
        raise ValueError('BASE_MOTION_OPERATION_INVALID')
    try:
        controller = _read_base(adapter)
    except Exception as error:
        controller = dict(state='UNKNOWN',error=str(error))
    return dict(lock=state,controller=controller,hardware_interlock='UNVERIFIED',**info)
