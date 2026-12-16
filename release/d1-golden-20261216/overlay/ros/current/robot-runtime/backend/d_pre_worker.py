"""One-way commissioning endpoints under the existing console owner. No continuation."""
import json
import math
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from contextlib import contextmanager

from contracts import resolve, runner_directory
from scale_lower_center import (LOWER, CENTER, DryerRuntime, emit, save, fetch_route,
                                place_route, validate_transform, ADJACENT_READ_MAX_S)


def check_active(out):
    if (out/'stop.request').exists():
        raise RuntimeError('STOP_REQUESTED')


def verify_opening(row, raw):
    if type(raw) not in (int,float) or not math.isfinite(raw):
        raise RuntimeError('GRIPPER_READBACK_INVALID')
    if row['action']=='F':
        expected=400
        if row['family']=='u0':
            from u0_concrete_fetch import GRIPPER_OPEN_RAW
            expected=GRIPPER_OPEN_RAW
        if abs(raw-expected)>20:
            raise RuntimeError(f'GRIPPER_OPEN_UNCONFIRMED: target={expected} actual={raw}')
    elif not 20<raw<380:
        raise RuntimeError(f'GRIPPER_HOLD_UNCONFIRMED: actual={raw}')


class Approach:
    def __init__(self, source, row, out):
        self.src, self.row, self.out = source, row, out
        self.pick = row['action']=='F'
        self.stage = 'PRE_ONLY_PREFLIGHT'
        self.payload = 'UNKNOWN'
        self.events = []

    @contextmanager
    def step(self, name):
        self.stage = name
        start = time.monotonic()
        emit(name, 'START', self.payload)
        status = 'FAILED'
        try:
            check_active(self.out)
            yield
            check_active(self.out)
            status = 'PASS'
        finally:
            elapsed = time.monotonic()-start
            self.events.append(dict(stage=name,state=status,elapsed_s=elapsed))
            emit(name,status,self.payload,phase_elapsed_s=elapsed)

    def transfer(self, target, move):
        target = validate_transform(target)
        save(self.out/'approach-target.json',dict(mode='PRE_V1',block=self.row['ros_code'],
             frame='BODY',target_m=target.tolist()))
        with self.step('MOVE_TO_PREGRASP' if self.pick else 'MOVE_TO_PREPLACE'):
            move()
        return target

    def actual(self):
        import numpy as np
        from ares_r.motion.tcp_profile import load_site_tcp, xyz_rpy_matrix
        src=self.src
        arm=src.load('config/robot_world.json')['arms']['right']
        base=src.transform_xyz_rpy(arm['base_xyz_m'],arm['base_rpy_rad'])
        sample=src.wait_stable()
        load_site_tcp(src.ROOT).right.require(sample)
        if sample.get('controller_health_passed') is not True or sample.get('in_position') is not True:
            raise RuntimeError('PRE_ONLY_NOT_SETTLED')
        return validate_transform(base@xyz_rpy_matrix(sample['tcp_mm_rad'],mm=True))

    def run(self,goal):
        from ares_r.motion.a0_transit import difference, require_at
        result=dict(success=False,mode='PRE_V1',run_id=self.out.parent.name,
                    request_id=goal['request_id'],block_id=self.row['ros_code'],
                    function=self.row['native_code'],events=self.events,transport_handoff_ready=False)
        try:
            family=self.row['family']
            from d_pre import approach, BUILD
            result['runner_build']=BUILD
            target=approach(self)
            with self.step('VERIFY_PRE_ARRIVAL'):
                if family=='dryer':
                    # Use a new TCP read under the same bound dryer request.
                    actual=self.dryer_actual
                else:
                    actual=self.actual()
                mm,deg=difference(target,actual)
                result.update(target_body=target.tolist(),actual_body=actual.tolist(),
                              error_mm=mm,error_deg=deg)
                require_at(target,actual,'PRE_ONLY')
            # A prior entry/open reading cannot establish the state at arrival.
            with self.step('VERIFY_PRE_GRIPPER'):
                self.payload='UNCERTAIN'
                reading=self.src.rpc('manual_gripper',dict(arm='right',operation='read'))
                if reading.get('state')!='SUCCEEDED':
                    raise RuntimeError('GRIPPER_READBACK_INVALID: '+str(reading.get('error',reading.get('state'))))
                result['arrival_opening_raw']=reading.get('actual_raw')
                verify_opening(self.row,result['arrival_opening_raw'])
                self.payload='GRIPPER_OPEN_CONFIRMED' if self.pick else 'HELD_CONFIRMED'
            terminal='PREGRASP_REACHED' if self.pick else 'PREPLACE_REACHED'
            emit(terminal,'CONFIRMED',self.payload)
            result.update(success=True,state=terminal,stage=terminal,arrival_verified=True)
        except Exception as exc:
            if self.stage in ('MOVE_TO_PREPLACE','MOVE_TO_PREGRASP','READ_PRE_POSE','VERIFY_PRE_ARRIVAL'):
                self.payload='UNCERTAIN'
            result.update(stage=self.stage,state='FAILED',error=str(exc))
            raise
        finally:
            result.update(payload_state=self.payload)
            save(self.out/'result.json',result)


def main():
    code,site,mode=sys.argv[1:]
    out=Path(os.environ['ARES_DRYER_RUN_OUTPUT'])
    goal=json.loads((out.parent/'authorization.json').read_text())
    row=resolve(goal)
    if mode!='pre' or row.get('mode')!='PRE_V1' or row['ros_code']!=code or not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN'):
        raise ValueError('PRE_ONLY_AUTHORIZATION_REQUIRED')
    from d_pre import profile
    from dmp_v2 import load_source
    from approach_only import scope_rpc
    profile(Path(site),row)
    directory=runner_directory(Path(site),row)
    sys.path.insert(0,str(directory))
    src,client_type=load_source(directory,row)
    if src.ROOT!=Path(site):
        raise RuntimeError('PRE_ONLY_SITE_CHANGED')
    out.mkdir(parents=True,exist_ok=False)
    scope_rpc(src,out,row)
    ctx=Approach(src,row,out)
    ctx.client_type=client_type
    ctx.run(goal)


if __name__=='__main__':
    main()
