"""Shared RU0F0..3 worker. Only an authorized console run can instantiate the site."""
import json
import os
from pathlib import Path
import sys
import time
import uuid

import numpy as np
from scipy.spatial.transform import Rotation as R

from u14_contract import BUILD, COUNTS, HOLD_MM, STAGES, TERMINAL, load_profile, policy
from u14_path import check_path, robot_geometry, level, require_at
from u0_concrete_fetch import grasp_targets
from ares_r.motion.tcp_profile import load_site_tcp, xyz_rpy_matrix

STROKE_SPEED = 70  # build.py pins the tested U-only feed and withdrawal speed.
HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'offline'))
from concrete_workcell import match_u_group, u14_step4, u14_step4_request


def write(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False))


def coords(m):
    return [*m[:3,3],*R.from_matrix(m[:3,:3]).as_euler('xyz')]


def stage(key,state='START',payload='UNKNOWN'):
    print(json.dumps(dict(progress='START' if state=='START' else 'END',stage=key,
                          state=state,payload_state=payload)),flush=True)


def opening(io, expected=None):
    reads=[]
    for i in range(3):
        io.guard()
        if i:
            io.sleep(.24)
        v=io.gripper('telemetry')['actual_raw']
        if type(v)!=int or not 0<=v<=1000:
            raise RuntimeError('U0_OPENING_INVALID')
        reads.append(v)
    print('U0_GRIPPER',reads,flush=True)
    if max(reads)-min(reads)>10 or (expected is not None and max(abs(x-expected) for x in reads)>20):
        raise RuntimeError(f'U0_GRIPPER_UNSTABLE_OR_CHANGED {reads} expected={expected}')
    return sorted(reads)[1]


def held(io,baseline=None):
    raw=opening(io,baseline)
    if not 500<=raw<=650:
        raise RuntimeError(f'U0_GRASP_UNCONFIRMED opening={raw} expected=500..650')
    return raw


def observe(io):
    return io.snapshot()


def perform(io,goal,out,pre_only):
    code=goal['block_id']
    rule=policy(code)
    io.expected_count=rule['expected_count']
    fixed=io.expected_count is not None
    last_leg='handover' if fixed else 'level'
    def destination(back):
        target=level(back)
        if fixed:
            target[:3,3]=np.asarray(HOLD_MM)/1000
        return target
    stage_name='U0_CHECK_START'
    payload='UNKNOWN'
    run=out.parent.name
    t0=time.monotonic()
    def mark(event,**fields):
        with (out/'timings.jsonl').open('a') as f:
            print(json.dumps(dict(event=event,elapsed_s=time.monotonic()-t0,**fields)),file=f)
    def begin(k):
        nonlocal stage_name
        io.guard()
        stage_name=STAGES[k]
        mark(stage_name)
        stage(stage_name,payload=payload)

    def move(label,targets,speed,expect,sequence=None):
        nonlocal actual,q
        io.guard()
        cmd=dict(arm='right',control_mode='JAKA_MOVEL',frame='BODY',translation_unit='m',
                 rotation_unit='rad',pose=coords(targets[0]),linear_speed_mm_s=speed)
        if sequence is not None:
            cmd=dict(sequence,linear_speed_mm_s=speed)
        mark(label+'_prepare',speed_mm_s=speed)
        plan=io.prepare(cmd)
        if (plan.get('arm')!='right' or plan.get('control_mode')!='JAKA_MOVEL' or
            plan.get('execution_package_ready') is not True or
            not np.allclose(plan['goal_joints_rad'],expect[0],rtol=0,atol=.008)):
            raise RuntimeError('U0_IK_BRANCH_CHANGED '+label)
        write(out/(label+'-plan.json'),plan)
        io.guard()
        mark(label+'_execute',plan_id=plan['plan_id'])
        io.execute(plan)
        mark(label+'_result')
        plans.append(plan['plan_id'])
        actual,q=observe(io)
        require_at(actual,targets[-1],label)
        if not np.allclose(q,expect[-1],rtol=0,atol=.008):
            raise RuntimeError('U0_ARRIVAL_BRANCH_CHANGED '+label)
        mark(label+'_verified')
        write(out/(label+'-arrival.json'),dict(actual_body=actual.tolist(),actual_rad=q.tolist()))

    plans=[]
    receipt=dict(stroke_speed_mm_s=STROKE_SPEED,request_id=goal['request_id'],run_id=run,block_id=code,function=rule['native_code'],expected_count=io.expected_count,
                 runner_build=BUILD,plans=plans,transport_handoff_ready=False)
    try:
        io.guard()
        actual,q=observe(io)
        initial_open=opening(io)
        if 20<initial_open<680:
            raise RuntimeError('U0_EMPTY_OPEN_HAND_REQUIRED: 检测到中间开度，核对空爪后预开至70%以上')
        begin(0)
        grasp,detection_id=io.detect()
        mark('detected')
        pre,grasp=grasp_targets({},grasp)
        receipt.update(detection_id=detection_id,object_count=io.object_count,pose_count=1)
        aim=[('pre',pre)]
        if not pre_only:
            up,back=map(np.asarray,u14_step4(grasp,pre,grasp))
            aim.extend([('advance',grasp),('lift',up),('retract',back),(last_leg,destination(back))])
        write(out/'targets.json',{k:m.tolist() for k,m in aim})
        predicted=io.plan(actual,q,aim)
        stage(stage_name,'PASS')
        begin(1)
        # Only elide a redundant position write for an already open, idle hand.
        reuse=False
        if abs(initial_open-700)<=10:
            fresh=io.gripper('telemetry')
            reuse=(fresh.get('status_code')==2 and fresh.get('fault_code')==0 and
                   type(fresh.get('actual_raw')) is int and abs(fresh['actual_raw']-700)<=10)
            if not reuse and (type(fresh.get('actual_raw')) is not int or
                              abs(fresh['actual_raw']-700)>20):
                raise RuntimeError('U0_PREOPEN_STATE_CHANGED')
        if not reuse:
            io.gripper('set',700)
        mark('preopen',reused=reuse)
        opening(io,700)
        move('pre',[pre],100,predicted[:1])
        raw=opening(io,700)
        payload='GRIPPER_OPEN_CONFIRMED'
        stage('PREGRASP_REACHED','CONFIRMED',payload)
        if pre_only:
            write(out/'approach-target.json',dict(mode='PRE_V1',block=code,frame='BODY',target_m=pre.tolist()))
            receipt.update(mode='PRE_V1',arrival_verified=True,state='PREGRASP_REACHED',
                           stage='PREGRASP_REACHED',target_body=pre.tolist(),actual_body=actual.tolist(),
                           arrival_opening_raw=raw)
        else:
            begin(2)
            move('advance',[grasp],STROKE_SPEED,predicted[1:2])
            stage(stage_name,'PASS')
            begin(3)
            payload='UNKNOWN'
            ack=io.gripper('catch')
            if (ack.get('acknowledged') is not True or ack.get('mode')!='CONTINUOUS' or
                    ack.get('speed_raw')!=500 or ack.get('threshold_raw')!=1000):
                raise RuntimeError('U0_CONTINUOUS_CLOSE_UNCONFIRMED')
            receipt.update(grip_command='0x18',continuous_ack=True,speed_raw=500,threshold_raw=1000)
            io.sleep(.6)
            initial=held(io)
            mark('grip_confirmed')
            payload='HELD_CONFIRMED'
            stage('GRASP_CONFIRMED','CONFIRMED',payload)
            actual,q=observe(io)
            require_at(actual,grasp,'after_close')
            begin(4)
            up,back=map(np.asarray,u14_step4(actual,pre,grasp))
            mark('withdraw_plan')
            bound=io.plan(actual,q,[('lift',up),('retract',back),(last_leg,destination(back))])
            mark('withdraw_planned')
            held(io,initial)
            move('withdraw',[up,back],STROKE_SPEED,bound[:2],u14_step4_request(actual,pre,grasp))
            io.verify_lift(plans[-1],up)
            stage('LIFT_CONFIRMED','CONFIRMED',payload)
            held(io,initial)
            stage('LIFT_WITHDRAW_CONFIRMED','CONFIRMED',payload)
            begin(5)
            target=destination(actual)
            receipt['withdrawal_body']=actual.tolist()
            expected=io.plan(actual,q,[(last_leg,target)])
            mark('level_planned')
            held(io,initial)
            move(last_leg,[target],10,expected)
            final=held(io,initial)
            receipt.update(state=TERMINAL,stage=TERMINAL,level_verified=True,grip_hold_verified=True,
                           opening_raw=final,initial_opening_raw=initial,terminal_pose=rule['terminal_pose'],
                           target_body=target.tolist(),actual_body=actual.tolist())
            stage('U0_LEVEL_FORWARD_CONFIRMED','CONFIRMED',payload)
        io.guard()
        mark('complete')
        receipt.update(success=True,payload_state=payload)
        write(out/'result.json',receipt)
        return receipt
    except Exception as exc:
        stage(stage_name,'FAILED',payload)
        write(out/'result.json',dict(receipt,success=False,stage=stage_name,state='FAILED',
                                     last_payload_state=payload,error=str(exc)))
        raise


class Site:
    sleep=staticmethod(time.sleep)

    def __init__(self,root,out):
        self.root,self.out=root,out
        self.profile=load_site_tcp(root)
        self.cfg=json.loads((root/'config/system.json').read_text())
        self.world=json.loads((root/'config/robot_world.json').read_text())
        mount=self.world['arms']['right']
        self.base=xyz_rpy_matrix(mount['base_xyz_m']+mount['base_rpy_rad'])
        self.token=os.environ['ARES_R_DEMO_CONSOLE_TOKEN']
        self.left=None
        if self.profile.right.slot!=15 or not self.token:
            raise RuntimeError('U0_TCP15_OR_AUTH_REQUIRED')

    def guard(self):
        if any((p/'stop.request').exists() for p in (self.out,self.out.parent)):
            raise RuntimeError('STOP_REQUESTED')

    def rpc(self,method,body=None):
        from urllib.request import Request,urlopen
        from urllib.error import HTTPError
        if method!='slot_abort_owned_motion':
            self.guard()
        args=[] if body is None else [dict(body,demo_console_token=self.token)]
        req=Request('http://127.0.0.1:8766/v1/call',data=json.dumps(dict(method=method,args=args)).encode(),
                    headers={'Content-Type':'application/json'})
        try:
            with urlopen(req,timeout=25 if method=='manual_pose_prepare' else 6) as f:
                return json.load(f)
        except HTTPError as exc:
            raise RuntimeError(exc.read().decode(errors='replace')[-1200:]) from exc

    def gripper(self,op,value=None):
        body=dict(arm='right',operation=op)
        if op=='set' and value==700:
            body.update(position_raw=value,authorization='SET MANUAL GRIPPER',command_id=uuid.uuid4().hex)
            result=self.rpc('manual_gripper',body)
        elif op in ('telemetry','catch'):
            result=self.rpc('slot_uvw_grip',dict(body,operation_key='u_close' if op=='catch' else 'read'))
        else:
            raise ValueError('U0_GRIPPER_COMMAND_INVALID')
        with (self.out/'grip.jsonl').open('a') as f:
            print(json.dumps(result),file=f)
        if result.get('state')!='SUCCEEDED':
            raise RuntimeError('U0_GRIPPER_COMMAND_UNCONFIRMED '+str(result))
        return result

    def snapshot(self):
        self.guard()
        s=self.profile.read(self.root,['right'])['right']
        return self.base@xyz_rpy_matrix(s['tcp_mm_rad'],mm=True),np.asarray(s['actual_rad'])

    def detect(self):
        from ares_r.adapters.epic import EpicClient
        ep=json.loads(json.dumps(self.cfg['epic']))
        ep['detection_max_attempts']=1
        ep['task_profiles']['right_pick'].update(object_id=14,command='320,2,14,1,1,0')
        def audit(v):
            with (self.out/'id14.jsonl').open('a') as f:
                print(json.dumps(v),file=f)
        client=EpicClient(ep)
        try:
            prof=client.profiles['right_pick']
            if (prof.output_frame not in ('right_base','right_arm_base_candidate') or
                (prof.command,prof.translation_unit,prof.rotation_unit,prof.orientation_convention)!=
                ('320,2,14,1,1,0','mm','deg','ZYX')):
                raise ValueError('U0_ID14_FRAME_MISMATCH')
            r=match_u_group(lambda _:client._detect_profile('right_pick','u14'),profile=prof,
                            expected_count=self.expected_count,selected_only=True,maximum_attempts=5,timeout_s=60,min_center_spacing_m=.001,
                            audit=audit,check_cancelled=self.guard)
            self.object_count=r.meta['object_count']
            return self.base@xyz_rpy_matrix(r.candidates[0].values()),r.request_id
        finally:
            client.close()

    def prepare(self,cmd):
        return self.rpc('manual_pose_prepare',cmd)

    def execute(self,p):
        pid=p['plan_id']
        try:
            ack=self.rpc('manual_pose_execute',dict(plan_id=pid,manifest_hash=p['manifest_hash'],
                command_id=uuid.uuid4().hex,authorization='EXECUTE MANUAL POSE',onsite_observer_confirmed=True))
            if ack.get('plan_id')!=pid or not ack.get('started'):
                raise RuntimeError('U0_DISPATCH_UNCONFIRMED')
            deadline=time.monotonic()+180
            while time.monotonic()<deadline:
                s=self.rpc('physical_status')
                if s.get('plan_id')!=pid:
                    raise RuntimeError('U0_PLAN_CHANGED')
                if s['state']=='SUCCEEDED' and s.get('execution_result',{}).get('target_reached') is True:
                    return
                if s['state']!='RUNNING':
                    log=self.root/'worklog/evidence/manual-pose'/pid/'execute.log'
                    raise RuntimeError('U0_MOTION_FAILED '+pid+' '+(log.read_text()[-720:] if log.exists() else s['state']))
                time.sleep(.1)
            raise TimeoutError('U0_ARRIVAL_TIMEOUT')
        except Exception:
            try:
                self.rpc('slot_abort_owned_motion',dict(plan_id=pid))
            except Exception as e:
                print('U0_STOP_UNCONFIRMED',str(e),flush=True)
            raise

    def verify_lift(self,pid,target):
        result=json.loads((self.root/'worklog/evidence/manual-pose'/pid/'execute/segment-1-execute/result.json').read_text())
        if result.get('state')!='ARRIVED' or result.get('success') is not True:
            raise RuntimeError('U0_LIFT_RECEIPT_MISSING')
        require_at(np.array(result['actual_body']),target,'lift')


    def plan(self,start,q,aim):
        from ares_r.adapters.jaka_sdk import JakaSdkArm,_value
        from ares_r.motion.controller_read_lease import controller_read_lease
        import yaml
        def read(name):
            return json.loads((self.root/name).read_text())
        cfg=self.cfg['jaka']
        with controller_read_lease('/tmp/ares-r-left-servo.lock'):
            left=JakaSdkArm('left',cfg['arms']['left'],cfg)
            try:
                ql=np.asarray(left.joint_position())
                if ql.shape!=(6,) or not np.isfinite(ql).all() or _value(left.robot.get_tool_id(),'left tool')!=self.profile.left.slot:
                    raise RuntimeError('U0_STATIC_LEFT_UNCONFIRMED')
                if self.left is not None and np.max(abs(ql-self.left))>.003:
                    raise RuntimeError('U0_LEFT_MOVED')
                self.left=ql
            finally:
                left.close()
        robot=yaml.safe_load((self.root/self.cfg['curobo']['robot_yaml']).read_text())
        ignore=robot.get('robot_cfg',robot)['kinematics']['self_collision_ignore']
        geometry=robot_geometry(read(self.cfg['robot_collision']['model']),self.world,ignore,
                                read('config/u0_model_frames.json'),self.profile,ql)
        with controller_read_lease():
            arm=JakaSdkArm('right',cfg['arms']['right'],cfg)
            try:
                if _value(arm.robot.get_tool_id(),'tool')!=15:
                    raise RuntimeError('U0_TCP15_REQUIRED')
                def solve(seed,m):
                    pose=coords(np.linalg.inv(self.base)@m)
                    pose[:3]=[float(v)*1000 for v in pose[:3]]
                    new=np.array(_value(arm.robot.kine_inverse(seed.tolist(),list(map(float,pose))),'ik'))
                    fk=_value(arm.robot.kine_forward(new.tolist()),'fk')
                    return new,self.base@xyz_rpy_matrix(fk,mm=True)
                return check_path(start,q,aim,solve,geometry,read('config/jaka_mini2_motion.site.json'),self.guard)
            finally:
                arm.close()


def main():
    from contracts import BLOCKS,resolve
    from u14_contract import register
    register(BLOCKS)
    code,site,mode=sys.argv[1:]
    root=Path(site)
    out=Path(os.environ['ARES_DRYER_RUN_OUTPUT'])
    goal=json.loads((out.parent/'authorization.json').read_text())
    row=resolve(goal)
    pre=row.get('mode')=='PRE_V1'
    if (code not in COUNTS or row['ros_code']!=code or mode!=('pre' if pre else 'execute') or
            goal.get('payload_session_id') or load_profile(root,code)!=json.loads((out.parent/'u0-profile.json').read_text())):
        raise RuntimeError('U0_RUN_BINDING_MISMATCH')
    out.mkdir(exist_ok=True)
    perform(Site(root,out),goal,out,pre)


if __name__=='__main__':
    main()
