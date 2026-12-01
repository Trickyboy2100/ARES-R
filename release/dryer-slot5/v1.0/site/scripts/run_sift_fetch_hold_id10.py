"""AC0F0 console client, reusing the commissioned preparation and its executor."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from ares_r.demos.sift_hold_delivery import AUTH, VERSION, load, validate_hold
from run_shaiwang_stage1 import request, TASK_ID

ROOT=Path(__file__).resolve().parents[1]


def main():
    if not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN'):
        raise PermissionError('AC0F0_CANONICAL_OWNER_REQUIRED')
    from ares_r.demos.startup_preflight import check_pick_start
    check_pick_start(ROOT)
    library=ROOT.parent/'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks'
    sys.path.insert(0,str(library))
    from blocks.runner import PayloadSessions
    from blocks.live_payload import prepared_binding, read_tool
    command=[sys.executable,str(ROOT/'scripts/run_sift_pick_reset_tcp3_candidate.py'),'--prepare']
    # Keep diagnostics streamed to the same Console child log.
    lines=[]
    with subprocess.Popen(command,cwd=ROOT,stdout=subprocess.PIPE,text=True) as child:
        for line in child.stdout:
            print(line,end='',flush=True);lines.append(line)
        if child.wait():raise RuntimeError('AC0F0_FRESH_PREPARATION_FAILED')
    prepared=Path(json.loads(lines[-1])['prepared']).resolve()
    out=prepared/'hold-execution'
    sessions=PayloadSessions(ROOT/'worklog/runtime/ros-business-payloads.sqlite')
    sid=None
    try:
        if sessions.active():raise RuntimeError('EXISTING_PAYLOAD_OR_RECOVERY_REQUIRED')
        binding=prepared_binding(ROOT,prepared,read_tool(ROOT))
        sid=sessions.create('sieve',binding['tool_revision'],binding['geometry_revision'],
                            {'binding':binding},state='PICK_IN_PROGRESS')
        job=request('/api/operations/pick-reset-timing/start',dict(prepared=str(prepared),
            task_demo_id=TASK_ID,hold_after_lift=True,authorization=AUTH,onsite_observer_confirmed=True))
        if job.get('state')!='RUNNING':raise RuntimeError('AC0F0_START_UNCERTAIN')
        while True:
            status=request('/api/operations/run-status')
            if status.get('study_output')!=str(out):raise RuntimeError('AC0F0_PHYSICAL_RUN_BINDING_CHANGED')
            if status['state']!='RUNNING':break
            time.sleep(.3)
        if status['state']!='SUCCEEDED' or status.get('study_state')!='COMPLETED':
            raise RuntimeError('AC0F0_HOLD_EXECUTION_FAILED: '+str(status))
        raw=load(out/'result.json'); proof=validate_hold(raw)
        proof.update(binding=binding,verification=proof['post_lift']['verification'])
        sessions.confirm_pick(sid,proof)
        result=dict(success=True,terminal_state='HELD_CONFIRMED',payload_session_id=sid,
            capability_version=VERSION,post_lift_verification_performed=True,
            post_lift_verification_mode='GRIPPER_ONLY',proof=proof)
        (out/'block_result.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result),flush=True)
    except BaseException:
        if sid and sessions.get(sid)['state']=='PICK_IN_PROGRESS':
            sessions.transition(sid,'PICK_IN_PROGRESS','UNCERTAIN')
        raise
    finally:sessions.close()

if __name__=='__main__':main()
