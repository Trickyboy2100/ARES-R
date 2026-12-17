"""RV0P0 right TCP15. All translations in BODY metres, local rotations right multiplied."""
import json
import math
import os
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation as R
from ares_r.adapters.epic import EpicClient
from ares_r.motion.tcp_profile import xyz_rpy_matrix
from u14_path import LEVEL, require_at
from u14_worker import Site, coords, held, stage, write
from concrete_workcell import _rigid_transform
from v16_contract import GROUPS, RELEASE_MODE, OPEN_MIN, OPEN_MAX, BUILD, CODE, LABELS, PATH_LABELS, LIFT_MM, SPEED, STAGES, TERMINAL, resolve, validate_result

COMMAND = '320,2,16,1,1,0'
MAX_FORWARD_DEG = 15
REAR_M = .075
PUSH_M = .100


def waypoints(target, wrist=90, rear=REAR_M):
    t = np.array(_rigid_transform(target))
    axis = t[:3,2]
    tilt = math.degrees(math.acos(float(np.clip(axis[0],-1,1))))
    if tilt > MAX_FORWARD_DEG:
        raise ValueError(f'V16_AXIS_NOT_FORWARD 偏离正前方 {tilt:.2f}°')
    if wrist not in (-90,90) or rear not in (.075,.1):
        raise ValueError('V16_GEOMETRY_INVALID')
    def at(xyz, orientation):
        m = np.eye(4)
        m[:3,3] = xyz
        m[:3,:3] = orientation
        return m
    point = t[:3,3]
    clear = point - rear*LEVEL[:,2]
    behind = point - rear*axis
    rolled = t[:3,:3] @ R.from_euler('z',wrist,degrees=True).as_matrix()
    return dict(above=at(point+[0,0,.05],LEVEL), seat=at(point,LEVEL),
                withdraw=at(clear,LEVEL), align=at(clear,t[:3,:3]),
                turn=at(clear,rolled), behind=at(behind,rolled),
                contact=at(point,rolled), push=at(point+PUSH_M*axis,rolled),
                exit=at(behind,rolled))


def lift_target(start):
    lifted = np.array(_rigid_transform(start), dtype=float)
    lifted[2,3] += LIFT_MM / 1000
    return lifted


def move_request(group, start, detected):
    targets=dict(lift70=lift_target(start),**waypoints(detected))
    poses=[coords(targets[k]) for k in GROUPS[group]]
    req=dict(arm='right',control_mode='JAKA_MOVEL',frame='BODY',
             translation_unit='m',rotation_unit='rad',pose=poses[0],
             linear_speed_mm_s=SPEED[group])
    if len(poses)>1:
        req.update(sequence_scope='DRYER_B_V1',sequence_body_poses=poses,sequence_grippers=[])
    return req


def check_motion(body, folder, run):
    bound=json.loads((folder/'targets.json').read_text())
    if bound['run_id']!=run or (folder/'result.json').exists():
        raise RuntimeError('V16_STALE_PLAN')
    for group in GROUPS:
        if (folder/(group+'-arrival.json')).exists():
            continue
        if (folder/(group+'-plan.json')).exists():
            raise RuntimeError('V16_ALREADY_PLANNED')
        need={'turn':'RELEASE','contact':'V_PUSHER_OPEN','push':'V_PRE_PUSH_OPEN'}.get(group)
        if need:
            proof=json.loads((folder/(need+'.json')).read_text())
            if proof.get('confirmed') is not True or proof.get('run_id')!=run:
                raise RuntimeError('V16_GRIP_NOT_VERIFIED')
        request={k:v for k,v in body.items() if k not in ('demo_console_token','slot_ros_owner')}
        if request!=move_request(group,bound['start'],bound['detected']):
            raise ValueError('V16_MOTION_MISMATCH '+group)
        return
    raise RuntimeError('V16_PLAN_COMPLETE')


def detection(response, base):
    meta = response.meta
    if (response.success is not True or meta.get('space_id')!=2 or meta.get('object_id')!=16
            or meta.get('request_command')!=COMMAND or meta.get('object_count')!=1
            or meta.get('pose_count')!=1 or len(response.candidates)!=1
            or meta.get('pose_frame')!='right_arm_base_candidate'
            or (meta.get('source_translation_unit'),meta.get('source_rotation_unit'))!=('mm','deg')):
        raise ValueError('V16_DETECTION_INVALID '+str(response.error or meta.get('object_count')))
    target = base @ xyz_rpy_matrix(response.candidates[0].values())
    waypoints(target)
    return target


class VSite(Site):
    def detect(self):
        ep = json.loads(json.dumps(self.cfg['epic']))
        ep['task_profiles']['right_place'].update(object_id=16,command=COMMAND)
        ep['detection_max_attempts']=1
        client=EpicClient(ep)
        try:
            seen=set()
            for i in range(5):
                self.guard()
                r=client._detect_profile_once('right_place','v16')
                write(self.out/f'id16-{i+1}.json',dict(raw=r.raw_response,meta=r.meta,
                      request_id=r.request_id,error=r.error))
                if not r.request_id or r.request_id in seen:
                    raise ValueError('V16_DUPLICATE_FRAME')
                seen.add(r.request_id)
                if not r.success and '3020' not in str(r.error)+' '+str(r.raw_response):
                    raise RuntimeError('V16_EPIC_ERROR '+str(r.error))
                try:
                    target=detection(r,self.base)
                except ValueError as e:
                    if i==4:
                        raise
                    print('V16_SKIP',i+1,str(e),flush=True)
                    continue
                return target,r.request_id
        finally:
            client.close()

    def gripper(self, op, value=None):
        if op=='telemetry' and value is None:
            return super().gripper(op)
        if op=='telemetry' and value==1000:
            result=self.rpc('slot_uvw_grip',dict(arm='right',operation='telemetry',
                            operation_key='read',v16_endpoint_raw=value))
        elif op=='set' and value==1000:
            command_id=uuid.uuid4().hex
            result=self.rpc('manual_gripper',dict(arm='right',operation='set',position_raw=value,
                            authorization='SET MANUAL GRIPPER',command_id=command_id))
        else:
            raise ValueError('V16_INVALID_GRIP')
        with (self.out/'grip.jsonl').open('a') as f:
            print(json.dumps(result),file=f)
        if op=='set':
            if (result.get('arm')!='right' or result.get('operation')!='set'
                    or result.get('command_id')!=command_id or result.get('target_raw')!=value
                    or result.get('motion_sent') is not True or result.get('duplicate_suppressed')
                    or result.get('state') not in ('SUCCEEDED','READBACK_FAILED')):
                raise RuntimeError('V16_GRIP_WRITE_UNCERTAIN 未确认开合指令，未重复下发')
            if result['state']=='READBACK_FAILED':
                print('V16_FIRST_READ_FAILED_POLL_ONLY',result.get('error'),flush=True)
        return result

    def sequence_proof(self, pid, targets, labels):
        directory=self.root/'worklog/evidence/manual-pose'/pid/'execute'
        for i,label in enumerate(labels,1):
            data=json.loads((directory/f'segment-{i}-execute/result.json').read_text())
            if data.get('state')!='ARRIVED' or data.get('success') is not True:
                raise RuntimeError('V16_MISSING_ARRIVAL '+label)
            actual=np.array(_rigid_transform(data['actual_body']))
            require_at(actual,targets[label],label)
            if label!=labels[-1]:
                write(self.out/(label+'-arrival.json'),dict(plan_id=pid,segment=i,actual_body=actual.tolist()))
        return json.loads((directory/'sequence-timing.json').read_text()).get('gaps_s',[])

    def verify_static_left(self):
        self.guard()
        q=np.asarray(self.profile.read(self.root,['left'])['left']['actual_rad'])
        if self.left is None or q.shape!=(6,) or not np.allclose(q,self.left,rtol=0,atol=.003):
            raise RuntimeError('V16_STATIC_LEFT_CHANGED')


GRIP_POLICY = 'V16_OPEN_TURN_V3'
GRIP_TIMEOUT_S = 4.0
GRIP_POLL_S = .12


def wait_for_endpoint(io, name, target, clock=time.monotonic):
    """Poll after one acknowledged write. Moving samples do not count as arrival."""
    if target!=1000:
        raise ValueError('V16_OPEN_ONLY')
    started = clock()
    deadline = started + GRIP_TIMEOUT_S
    previous = None
    stable = []
    samples = []
    retries = 0
    wire_values = []
    while clock() < deadline:
        io.guard()
        feedback = io.gripper('telemetry',target)
        io.guard()
        if feedback.get('state')=='READ_RETRY':
            retries+=1
            if retries>2:
                raise RuntimeError(f'V16_GRIP_READ_FAILED {name} 通信异常，补读两次仍未确认')
            stable.clear()
            io.sleep(min(GRIP_POLL_S,max(0,deadline-clock())))
            continue
        raw = feedback.get('actual_raw')
        status = feedback.get('status_code')
        stamp = feedback.get('at_unix')
        if (feedback.get('state') != 'SUCCEEDED' or feedback.get('fault_code') != 0
                or type(raw) is not int or not 0 <= raw <= 1000
                or type(status) is not int or not 1 <= status <= 6
                or type(stamp) not in (int,float) or not math.isfinite(stamp)):
            raise RuntimeError(f'V16_GRIP_FEEDBACK_INVALID {name} raw={raw} status={status}')
        if previous is not None and stamp <= previous:
            raise RuntimeError(f'V16_GRIP_STALE {name} at={stamp}')
        wire = feedback.get('opening_wire_raw')
        if (feedback.get('arm')!='right' or type(wire) is not int or
                not (wire==raw or (wire==65535 and raw==0) or
                     (status==1 and raw==1000 and 1001<=wire<=OPEN_MAX
                      and feedback.get('full_open_boundary') is True))):
            raise RuntimeError(f'V16_GRIP_WIRE_INVALID {name} wire={wire} raw={raw}')
        previous = stamp
        samples.append((wire,status))
        wire_values.append(wire)
        if clock() >= deadline:
            break
        if status == 1 and OPEN_MIN <= wire <= OPEN_MAX:
            stable = (stable + [raw])[-3:]
            if len(stable)==3 and max(stable)-min(stable)<=10:
                return dict(samples=len(samples),stable_raw=stable,status_code=status,
                            stable_wire_raw=wire_values[-3:],read_retries=retries,
                            elapsed_s=round(clock()-started,4))
        else:
            stable.clear()
        io.sleep(min(GRIP_POLL_S,max(0,deadline-clock())))
    raise TimeoutError(f'V16_GRIP_SETTLE_TIMEOUT {name} target={target} '
                       f'last_raw_status={samples[-5:]} 未确认到位，未重复下发')


def perform(io, goal, out):
    """Preflight every segment before dispatch. Never resend a motion or grip write."""
    run=out.parent.name
    receipt=dict(block_id=CODE,request_id=goal['request_id'],run_id=run,runner_build=BUILD,
                 function='AV0P0',transport_handoff_ready=False,success=False,
                 wrist_deg=90,retreat_mm=75,push_mm=100,steps=[],plans={},payload_state='UNKNOWN',
                 gripper_policy=GRIP_POLICY,gripper_arrivals={},verified_segments=[],
                 session_times={},sequence_gaps_s={},speeds_mm_s=SPEED,
                 release_mode=RELEASE_MODE,support_sensing='EXTERNAL_NOT_MEASURED')
    def mark(label, state='START'):
        receipt['stage']=label
        stage(label,state,receipt['payload_state'])
    def done(i):
        receipt['steps'].append(STAGES[i])
        mark(STAGES[i],'CONFIRMED')
    def check_pose(label):
        actual,q=io.snapshot()
        require_at(actual,targets[label],label)
        if not np.allclose(q,expected[label],rtol=0,atol=.008):
            raise RuntimeError('V16_BRANCH_CHANGED '+label)
        return actual,q
    def move(label):
        io.guard()
        began=time.monotonic()
        labels=GROUPS[label]
        first=labels[0]
        mark('V_LIFT70_AND_ABOVE' if label=='above' else 'V_MOVE_'+'_'.join(labels).upper())
        plan=io.prepare(move_request(label,start,target))
        prepared=time.monotonic()
        pid=plan['plan_id']
        if (not pid or pid in receipt['plans'].values() or plan.get('arm')!='right'
                or plan.get('control_mode')!='JAKA_MOVEL' or plan.get('execution_package_ready') is not True
                or np.shape(plan.get('goal_joints_rad'))!=(6,)
                or not np.allclose(plan['goal_joints_rad'],expected[first],rtol=0,atol=.008)):
            raise RuntimeError('V16_PLAN_MISMATCH '+label)
        write(out/(label+'-plan.json'),plan)
        io.guard()
        if label=='above':
            current,joints=io.snapshot()
            require_at(current,start,'V16_START_CHANGED')
            if not np.allclose(joints,start_q,rtol=0,atol=.008):
                raise RuntimeError('V16_START_BRANCH_CHANGED')
        dispatched=time.monotonic()
        io.execute(plan)
        ended=time.monotonic()
        if len(labels)>1:
            gaps=io.sequence_proof(pid,targets,labels)
            receipt['sequence_gaps_s'][label]=gaps
            if label=='above':
                receipt.update(lift_mm=LIFT_MM,lift_verified=True,approach_gaps_s=gaps)
                mark('V_LIFT70_VERIFIED','CONFIRMED')
        actual,q=check_pose(label)
        receipt['verified_segments'].extend(labels)
        receipt['session_times'][label]=dict(prepare_s=prepared-began,guard_s=dispatched-prepared,
                                            execute_s=ended-dispatched,verify_s=time.monotonic()-ended)
        write(out/(label+'-arrival.json'),dict(plan_id=pid,actual_body=actual.tolist(),actual_rad=q.tolist()))
        receipt['plans'][label]=pid
    def set_opening(name,value):
        io.guard()
        mark(name)
        io.guard()
        ack=io.gripper('set',value)
        evidence=wait_for_endpoint(io,name,value)
        evidence.update(command_id=ack['command_id'],first_read=ack['state'],
                        first_read_error=ack.get('error',''))
        receipt['gripper_arrivals'][name]=evidence
        write(out/(name+'.json'),dict(confirmed=True,run_id=run,target_raw=value,**evidence))
    try:
        mark('V_SCAN_ID16')
        initial=held(io)
        receipt['payload_state']='HELD_CONFIRMED'
        target,receipt['detection_id']=io.detect()
        start,start_q=io.snapshot()
        targets=dict(lift70=lift_target(start),**waypoints(target))
        write(out/'targets.json',dict(run_id=run,start=start.tolist(),
                                    detection_id=receipt['detection_id'],detected=target.tolist(),
                                    **{k:v.tolist() for k,v in targets.items()}))
        def preflight(labels,observation):
            io.guard()
            actual,q=observation
            ends=io.plan(actual,q,[(label,targets[label]) for label in labels])
            if len(ends)!=len(labels):
                raise RuntimeError('V16_INCOMPLETE_PLAN')
            return dict(zip(labels,ends))
        mark('V_FULL_PREFLIGHT')
        expected=preflight(PATH_LABELS,(start,start_q))
        held(io,initial)
        move('above')
        held(io,initial)
        done(0)
        move('seat')
        io.verify_static_left()
        held(io,initial)
        actual,q=check_pose('seat')
        io.guard()
        done(1)
        # An arrival proof binds the release to this execution. It does not sense the fixture.
        receipt['seat_verified']=True
        write(out/'release-ready.json',dict(run_id=run,request_id=goal['request_id'],
              plan_id=receipt['plans']['seat'],detection_id=receipt['detection_id'],
              mode=RELEASE_MODE,verified_at=time.monotonic(),seat_verified=True))
        io.guard()
        receipt['payload_state']='UNCERTAIN'
        set_opening('RELEASE',1000)
        receipt.update(payload_state='RELEASED_CONFIRMED',release_verified=True)
        mark('GRIPPER_RELEASE_CONFIRMED','CONFIRMED')
        move('turn')
        done(2)
        receipt['open_turn']=True
        set_opening('V_PUSHER_OPEN',1000)
        receipt['pusher_open']=True
        done(3)
        move('contact')
        opening=wait_for_endpoint(io,'V_PRE_PUSH_OPEN',1000)
        write(out/'V_PRE_PUSH_OPEN.json',dict(confirmed=True,run_id=run,**opening))
        move('push')
        receipt['pushed']=True
        mark('V_PUSH_ENDPOINT','CONFIRMED')
        move('exit')
        wait_for_endpoint(io,'V_EXIT_OPEN',1000)
        receipt['exited']=True
        done(4)
        receipt.update(state=TERMINAL,success=True)
        validate_result(receipt,goal,run)
        return receipt
    except Exception as e:
        receipt.update(state='FAILED',error=str(e),success=False)
        raise
    finally:
        write(out/'result.json',receipt)


def main():
    code,site,mode=sys.argv[1:]
    out=Path(os.environ['ARES_DRYER_RUN_OUTPUT'])
    root=Path(site)
    goal=json.loads((out.parent/'authorization.json').read_text())
    row=resolve(goal)
    if (code!=CODE or row['ros_code']!=CODE or mode!='execute'
            or out.parent.parent.resolve()!=(root/'worklog/evidence/demo-console').resolve()
            or out.name!='native-run'):
        raise RuntimeError('V16_RUN_BINDING_MISMATCH')
    out.mkdir(exist_ok=True)
    with (out/'v16-started').open('x') as f:
        f.write(goal['request_id'])
    perform(VSite(root,out),goal,out)


if __name__=='__main__':
    main()
