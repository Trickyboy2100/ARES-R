"""ROS-independent transport of the canonical slot job."""
import json
import time
from urllib.error import HTTPError
from urllib.request import Request,urlopen

from contracts import execution_alias
from v16_contract import resolve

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
    from ares_r.ros_goal_transport import run_goal
    try:
        row=resolve(goal)
    except (ValueError,PermissionError) as error:
        return dict(success=False,code=str(error),terminal_state='REJECTED_NO_DISPATCH')
    return run_goal(goal,execution_alias(row),call,cancelled=cancelled,feedback=feedback,
                    sleep=sleep,clock=clock)
