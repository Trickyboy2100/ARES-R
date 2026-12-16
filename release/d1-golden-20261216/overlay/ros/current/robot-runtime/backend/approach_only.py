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

    def scale(self):
        src, row = self.src, self.row
        with self.step('CHECK_LOWER_CENTER'):
            profile=json.loads((self.out.parent/'scale-profile.json').read_text())
            rt=DryerRuntime(src,row,profile,self.out)
            pose,align=rt.entry_pose() if rt.fast else (rt.check_at(LOWER),False)
            stamp=time.monotonic()
        if self.pick:
            with self.step('CHECK_GRIPPER_COMMUNICATION'):
                rt.check_gripper_communication()
        else:
            with self.step('VERIFY_INCOMING_GRIP'):
                rt.verify_grasp('place-entry')
                self.payload='HELD_CONFIRMED'
        if align:
            with self.step('ALIGN_LOWER_CENTER'):
                pose=rt.move_saved(LOWER,40,entry=True)
                stamp=time.monotonic()
        first=row['ros_code']=='RA0P0'
        speed=rt.transit.linear_speed_mm_s if rt.fast else 100
        if not self.pick and not first:
            with self.step('LIFT_TO_CENTER'):
                pose=rt.move_saved(CENTER,speed)
                stamp=time.monotonic()
        with self.step('SCAN_ID'+str(row['epic_id'])):
            target=rt.detect(verified_pose=pose) if time.monotonic()-stamp <= ADJACENT_READ_MAX_S else rt.detect()
        if self.pick:
            pre=fetch_route(target)[0]
            with self.step('OPEN_FOR_PREGRASP'):
                src.grip(400,self.out)
                self.payload='GRIPPER_OPEN_CONFIRMED'
            return self.transfer(pre,lambda:src.move(pre,'JAKA_MOVEL'))
        above=place_route(target,row['station'])[0]
        if first:
            def center():
                emit('CENTER_CONFIRMED','CONFIRMED',self.payload)
            return self.transfer(above,lambda:rt.lift_and_preplace(above,speed,center))
        return self.transfer(above,lambda:rt.move(above,'preplace',speed=speed))

    def dryer(self):
        from dryer_proof import hold
        src, row = self.src,self.row
        src._TIMING_DIR=self.out
        def bound(args):
            if not self.pick:
                with self.step('VERIFY_INCOMING_GRIP'):
                    hold(src,self.out,'place-entry')
                    self.payload='HELD_CONFIRMED'
                with self.step('START_LOWER_CENTER'):
                    src.move_lower_center(self.out,'start')
            with self.step('SCAN_ID3'):
                _,_,_,target=src.scan_with_reader(args.slot,self.out,True)
                route=src.slot_path(args.slot,target)
                save(self.out/'slot-motion.json',src.geometry_record(route))
            if self.pick:
                pre=route['pre']
                # scan_with_reader leaves the prefetched SDK session in the
                # request stack. Consume it before the separate gripper RPC.
                # move() will still check a fresh start after the fingers open.
                with self.step('SETTLE_BEFORE_OPEN'):
                    src.wait_stable()
                    src.check_stop()
                with self.step('OPEN_FOR_PREGRASP'):
                    src.grip(400,self.out)
                    self.payload='GRIPPER_OPEN_CONFIRMED'
            else:
                # The first physical waypoint is the fixed transit for P2, the
                # clearance pose for P1/3/4, and directly above for P5/6.
                pre=route['place_approach'][0]
            target=self.transfer(pre,lambda:src.move(pre,'JAKA_MOVEL'))
            with self.step('READ_PRE_POSE'):
                self.dryer_actual=self.actual()
            return target
        args=SimpleNamespace(slot=row['slot'],execute=True,check_runtime=False)
        return src.bind_request(row['action'],bound)(args)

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

    def u0(self):
        import u0_concrete_fetch as u
        from tcp_transition import reset_target, move_from_checked_pose
        from ares_r.motion.a0_transit import difference
        src=self.src
        with self.step('U0_CHECK_START'):
            profile=json.loads((self.out.parent/'u0-profile.json').read_text())
            u.validate_profile(profile)
            self.actual()
            reset_target(src.ROOT,'right/center')
        with self.step('U0_SCAN_ID12'):
            arm=src.load('config/robot_world.json')['arms']['right']
            base=src.transform_xyz_rpy(arm['base_xyz_m'],arm['base_rpy_rad'])
            pre,grasp=u.grasp_targets(profile,u.detect_target(profile,src,base,self.out))
            save(self.out/'grasp-targets.json',dict(pregrasp_body_tcp=pre.tolist(),grasp_body_tcp=grasp.tolist()))
        with self.step('U0_OPEN_GRIPPER'):
            if src.rpc('slot_u0_gripper',dict(position_raw=u.GRIPPER_OPEN_RAW)).get('state')!='PASS':
                raise RuntimeError('U0_GRIPPER_COMMAND_UNVERIFIED')
            self.payload='GRIPPER_OPEN_CONFIRMED'
        def transfer():
            mm,deg=difference(pre,self.actual())
            if mm>1 or deg>u.ORIENTATION_TOLERANCE_DEG:
                move_from_checked_pose(src,pre,'CUROBO_SERVOJ')
        return self.transfer(pre,transfer)

    def run(self,goal):
        from ares_r.motion.a0_transit import difference, require_at
        result=dict(success=False,mode='PRE_V1',run_id=self.out.parent.name,
                    request_id=goal['request_id'],block_id=self.row['ros_code'],
                    function=self.row['native_code'],events=self.events,transport_handoff_ready=False)
        try:
            family=self.row['family']
            target={'dryer':self.dryer,'scale_v3':self.scale,'u0':self.u0}[family]()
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


def proof(result,goal,row,out):
    expected='PREGRASP_REACHED' if row['action']=='F' else 'PREPLACE_REACHED'
    payload='GRIPPER_OPEN_CONFIRMED' if row['action']=='F' else 'HELD_CONFIRMED'
    required=dict(success=True,mode='PRE_V1',arrival_verified=True,block_id=row['ros_code'],
                  run_id=out.parent.name,request_id=goal['request_id'],function=row['native_code'],
                  state=expected,stage=expected,payload_state=payload,transport_handoff_ready=False)
    if any(type(result.get(k))!=type(value) or result[k]!=value for k,value in required.items()):
        raise RuntimeError('PRE_ONLY_RECEIPT_MISMATCH')
    from ares_r.motion.a0_transit import require_at
    verify_opening(row,result.get('arrival_opening_raw'))
    check_active(out)
    bound=json.loads((out/'approach-target.json').read_text())
    if bound!=dict(mode='PRE_V1',block=row['ros_code'],frame='BODY',target_m=result['target_body']):
        raise RuntimeError('PRE_ONLY_TARGET_CHANGED')
    require_at(validate_transform(result['target_body']),validate_transform(result['actual_body']),'PRE_ONLY')
    return dict(native=result,success=True,code=expected,terminal_state=expected,
                run_id=out.parent.name,request_id=goal['request_id'],block_id=row['ros_code'],
                payload_session_id='',payload_state=payload,mode='PRE_V1',
                evidence_uri=str(out/'result.json'),transport_handoff_ready=False)


def main():
    code,site,mode=sys.argv[1:]
    out=Path(os.environ['ARES_DRYER_RUN_OUTPUT'])
    goal=json.loads((out.parent/'authorization.json').read_text())
    row=resolve(goal)
    if mode!='pre' or row.get('mode')!='PRE_V1' or row['ros_code']!=code or not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN'):
        raise ValueError('PRE_ONLY_AUTHORIZATION_REQUIRED')
    sys.path.insert(0,str(runner_directory(Path(site),row)))
    if row['family']=='dryer':
        import dryer_v2 as src
        if src.HERE!=runner_directory(Path(site),row).resolve():
            raise ValueError('DRYER_PARAMETERS_PATH_CHANGED')
    else:
        import dryer_actions as src
    if src.ROOT!=Path(site):
        raise RuntimeError('PRE_ONLY_SITE_CHANGED')
    out.mkdir(parents=True,exist_ok=True)
    from ares_r.motion.block_speed import begin, wrap
    speeds=begin(site,out.parent,code,True)
    src.rpc=wrap(src.rpc,out.parent,code,True,speeds)
    scope_rpc(src,out,row)
    Approach(src,row,out).run(goal)


def scope_rpc(src,out,row):
    rpc=src.rpc
    active_plan=None
    def scoped(method,*args):
        nonlocal active_plan
        if method=='operations_stop':
            if not active_plan:
                raise RuntimeError('PRE_ONLY_NO_OWNED_PLAN')
            return rpc('slot_abort_owned_motion',dict(plan_id=active_plan))
        if method not in ('physical_status','slot_abort_owned_motion'):
            check_active(out)
        if method=='manual_pose_prepare' and any(k in args[0] for k in ('sequence_body_poses','sequence_grippers')):
            raise ValueError('PRE_ONLY_NO_CONTINUATION')
        if method=='manual_pose_execute':
            active_plan=args[0]['plan_id']
        try:
            return rpc(method,*args)
        except RuntimeError as error:
            if method in ('manual_gripper','slot_u0_gripper') and 'SDK_READ_DEFERRED_NATIVE_OWNER_ACTIVE' in str(error):
                raise RuntimeError('GRIPPER_SDK_BUSY: SDK_READ_DEFERRED_NATIVE_OWNER_ACTIVE') from error
            raise
    src.rpc=scoped


if __name__=='__main__':
    main()
