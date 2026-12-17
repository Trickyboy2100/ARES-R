"""Only the U worker owning the current job may request a physical sustained catch."""
import json
from u14_contract import COUNTS
import os
from pathlib import Path
import time

from ares_r.adapters.continuous_grip import ContinuousGripper, grasp_step
from ares_r.motion.controller_read_lease import controller_read_lease


def v16_endpoint(sample, target):
    """Input is a CRC-checked Modbus sample. Do not relax limits for other actions."""
    from v16_contract import OPEN_MAX
    wire=sample['opening_wire_raw']
    if (target==1000 and sample['status_code']==1 and sample['fault_code']==0
            and type(wire) is int and 1001<=wire<=OPEN_MAX and sample['actual_raw']==wire):
        return dict(sample,actual_raw=1000,full_open_boundary=True)
    return sample


def command(backend,body,owner):
    console=backend._console()
    op=body.get('operation')
    if op not in ('telemetry','catch') or body.get('arm')!='right':
        raise ValueError('UVW_GRIP_INVALID')
    backend.roundtrip.check_physical_access(body)
    backend.physical_status()
    with console.lock,backend._physical_guard:
        job=console.job
        if not owner(backend,body) or (job.get('demo_id') not in COUNTS and not (job.get('demo_id')=='RV0P0' and op=='telemetry')):
            raise RuntimeError('UVW_GRIP_OWNER_REQUIRED')
        if backend._base_running or backend._physical_process is not None:
            raise RuntimeError('UVW_GRIP_BUSY')
        device=ContinuousGripper('right',backend.dispatcher.config['grippers']['right'])
        folder=Path(job['output'])/'native-run'
        def record(data):
            with (folder/'continuous-grip.jsonl').open('a') as f:
                print(json.dumps(data),file=f,flush=True)
        with controller_read_lease():
            endpoint=body.get('v16_endpoint_raw')
            v_read=(job.get('demo_id')=='RV0P0' and op=='telemetry'
                    and type(endpoint) is int and endpoint==1000)
            try:
                sample=device.telemetry()
            except RuntimeError as exc:
                # Only short reads and invalid frames are transient. No operation retry.
                text=str(exc)
                if not v_read or not (text=='UVW_TELEMETRY_CRC_OR_HEADER' or
                        text.startswith('right gripper response length ')):
                    raise
                failure=dict(state='READ_RETRY',error=text,at_unix=time.time())
                record(failure)
                return failure
            if v_read:
                sample=v16_endpoint(sample,endpoint)
            record(sample)
            device.check(sample)
            if op=='telemetry':
                return dict(state='SUCCEEDED',**sample)
            if (job.get('execution_mode')=='PRE_V1' or body.get('operation_key')!='u_close'
                    or not (folder/'advance-arrival.json').is_file()):
                raise RuntimeError('U0_CATCH_REQUIRES_ARRIVAL')
            plan=json.loads((folder/'advance-plan.json').read_text())
            state=backend._physical_state
            pid=plan['plan_id']
            if (pid not in console.slot_plans or state.get('plan_id')!=pid or
                    state.get('state')!='SUCCEEDED' or state.get('execution_result',{}).get('target_reached') is not True):
                raise RuntimeError('U0_ADVANCE_NOT_CONFIRMED')
            if abs(sample['actual_raw']-700)>20:
                raise RuntimeError('U0_PREOPEN_CHANGED')
            if not owner(backend,body):
                raise RuntimeError('STOP_REQUESTED')
            intent=folder/'continuous-close-intent.json'
            with intent.open('x') as f:
                json.dump(dict(run_id=job['run_id'],plan_id=pid,at_unix=time.time()),f)
                f.flush()
                os.fsync(f.fileno())
            console.slot_dispatch=True
            try:
                if console.cancel.is_set():
                    raise RuntimeError('STOP_REQUESTED')
                ack=grasp_step(device,job['demo_id'],'u_close')
            except Exception as exc:
                record(dict(state='UNKNOWN',error=str(exc),at_unix=time.time()))
                raise RuntimeError('U0_CONTINUOUS_CLOSE_UNCONFIRMED: '+str(exc)) from exc
            record(dict(ack,at_unix=time.time()))
            return dict(state='SUCCEEDED',**ack)

