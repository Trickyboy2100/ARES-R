"""ROS-independent transport of the canonical slot job."""
import json
import time
from urllib.error import HTTPError
from urllib.request import Request,urlopen

from contracts import execution_alias, resolve

TERMINAL={'SUCCEEDED','FAULT','STOPPED','RECOVERY_REQUIRED'}


def backend_call(url, method, *args):
    request=Request(url.rstrip('/')+'/v1/call',
                    data=json.dumps(dict(method=method,args=args)).encode(),
                    headers={'Content-Type':'application/json'})
    try:
        with urlopen(request,timeout=5) as response:
            return json.load(response)
    except HTTPError as err:
        raw=err.read().decode(errors='replace')
        raise RuntimeError(raw) from err


def run(goal, call, *, cancelled, feedback, sleep=time.sleep, clock=time.monotonic):
    ident=''
    attempted=False
    try:
        row=resolve(goal)
        if cancelled():
            return dict(success=False,code='CANCELLED_BEFORE_DISPATCH',terminal_state='STOPPED')
        target=execution_alias(row)
        attempted=True
        job=call('demo_console_start',dict(goal,alias=target,authorization='RUN '+target))
        ident=job['run_id']
        stopped=False
        started=clock()
        cursor=0
        previous=None
        while True:
            if job.get('run_id')!=ident:
                raise RuntimeError('RUN_BINDING_CHANGED')
            elapsed=clock()-started
            events=job.get('slot_events', [])
            for event in events[cursor:]:
                feedback(dict(run_id=ident,stage=event['stage'],state=event['state'],
                              payload_state=event['payload_state'],elapsed_s=elapsed))
            cursor=len(events)
            key=(job.get('stage',''),job['state'],job.get('payload_state','UNKNOWN'))
            if key!=previous:
                feedback(dict(run_id=ident,stage=key[0],state=key[1],
                              payload_state=key[2],elapsed_s=elapsed))
                previous=key
            if job['state'] in TERMINAL:
                result=dict(job.get('result') or {})
                if not result:
                    result=dict(success=False,code='TERMINAL_PROOF_UNAVAILABLE',terminal_state=job['state'])
                return dict(result,run_id=ident,block_id=goal['block_id'])
            if (cancelled() or clock()-started>510) and not stopped:
                call('slot_run_stop',ident)
                stopped=True
            if clock()-started>555:
                raise TimeoutError('SLOT_STOP_RESULT_UNVERIFIED')
            sleep(.25)
            job=call('slot_run_status',ident)
    except Exception as error:
        return dict(success=False,code='BACKEND_START_OR_RESULT_UNCERTAIN' if attempted else str(error),
                    terminal_state='UNCERTAIN' if attempted else 'REJECTED_NO_DISPATCH',
                    run_id=ident,error=str(error),automatic_retry=False)
