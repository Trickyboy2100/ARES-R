"""Canonical-owned execution, correlation, and persisted terminal results."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from contracts import (BLOCKS, SLOT2_PATH_REVISION, STRATEGY, alias, execution_alias,
                       execution_row)
from v16_contract import resolve, validate_result as verify_v16, BUILD as V16_BUILD
from b_rc2_inputs import runner_directory
from payload import active_state, bind, finish
from scale_lower_center import profile_for
from dmp_v2 import load_profile as load_dmp_v2_profile
from slot_diagnostics import classify
from milestones import observe
from u14_contract import (TERMINAL as U0_TERMINAL, load_profile as load_u0_profile,
                          register, validate_result, COUNTS, BUILD as U0_BUILD)
register(BLOCKS)

HERE = Path(__file__).resolve().parent
TERMINAL = {'SUCCEEDED','FAULT','STOPPED','RECOVERY_REQUIRED'}


def install(base):
    from ares_r.demos.registry import _atomic_json

    class SlotConsole(base):
        def catalog(self):
            result = super().catalog()
            from ares_r.ros_function_interface import current_routes, delivered
            routes = current_routes(Path(self.root))[1]
            accepted = {k for k,(entry,error) in routes.items() if not error
                        and k in BLOCKS and entry.get('expected_profile_revision') == BLOCKS[k]['revision']
                        and delivered(Path(self.root), entry)}
            result['demos'].extend(dict(
                alias=alias(code), demo_id=code, strategy=STRATEGY,
                title=('右臂回 '+row['pose_id'].split('/')[-1] if row['family']=='reset' else row.get('title',code+(' · ROS1 正式交付' if code in accepted else ' · ROS1 现场验收'))), ros_code=code, hidden_version_entry=True,
                profile_revision=row['revision'], slot=row['slot'],
                **({'path_revision': SLOT2_PATH_REVISION} if row['family']=='dryer' and row['slot']==2 else {}),
                execution_ready=row['family'] not in ('scale_v3','dmp_v2','u0'),
                physical_start_enabled=row['family'] not in ('scale_v3','dmp_v2','u0'),
                delivered=code in accepted, delivery_ros_ready=code in accepted,
            ) for code,row in BLOCKS.items())
            return result

        def start(self, body):
            if not str(body.get('alias','')).startswith('ros-slot-'):
                raise RuntimeError('ARES_TCP_LEGACY_MOTION_NOT_MIGRATED')
            row = resolve(body)
            from tcp_transition import require_route
            require_route(self.root, row['ros_code'], row['revision'])
            if body['alias'] != execution_alias(row):
                raise ValueError('ACTION_ALIAS_MISMATCH')
            if row['family']=='u0' and body.get('payload_session_id'):
                raise ValueError('U0_EMPTY_HAND_REQUIRED')
            if row['family'] == 'dual_transfer':
                from dual_transfer import read_profile
                read_profile(self.root)
            elif row['family']!='v16':
                runner_directory(self.root,row)
            key = hashlib.sha256(body['request_id'].encode()).hexdigest()
            index = self.root/'worklog/runtime/slot-ros-requests'/f'{key}.json'
            with self.lock:
                if index.exists():
                    existing = json.loads(index.read_text())
                    if existing['goal'] != body:
                        raise ValueError('REQUEST_ID_PAYLOAD_CHANGED')
                    if not existing.get('run_id'):
                        raise RuntimeError('DUPLICATE_START_UNCERTAIN')
                    return dict(self.slot_status(existing['run_id']),duplicate_suppressed=True)
                if self.active():
                    raise RuntimeError("SLOT_CONSOLE_BUSY")
                _atomic_json(index,dict(goal=body))
                self.slot_plans = set()
                self.slot_dispatch = False
                try:
                    job = super().start(body)
                except Exception:
                    # Only a reservation was written. Leave it as non-replayable
                    # because the backend may already have started a thread.
                    raise
                _atomic_json(index,dict(goal=body,run_id=job['run_id']))
                return job

        def slot_status(self, run_id):
            if not re.fullmatch('[0-9a-f]{32}',run_id):
                raise ValueError('INVALID_RUN_ID')
            with self.lock:
                if self.job.get('run_id')==run_id and self.job.get('strategy')==STRATEGY:
                    return dict(self.job)
                path=self.root/'worklog/evidence/demo-console'/run_id/'slot-terminal.json'
                if not path.is_file():
                    raise RuntimeError('SLOT_RUN_STATUS_UNAVAILABLE')
                return json.loads(path.read_text())

        def slot_stop(self, run_id):
            with self.lock:
                job=self.slot_status(run_id)
                if job['state'] in TERMINAL:
                    return job
                if BLOCKS.get(job.get('demo_id'), {}).get('family') == 'dual_transfer':
                    stop = Path(job['output'])/'native-run'/'stop.request'
                    stop.parent.mkdir(parents=True,exist_ok=True)
                    stop.write_text('OPERATOR_STOP\n')
                self.backend.operations_stop()
                return dict(run_id=run_id,state='STOP_REQUESTED')

        def _tail_progress(self, log, offset):
            if (self.job.get('strategy') != STRATEGY or
                    not (str(self.job.get('demo_id', '')).startswith('RB') or execution_row(self.job).get('family') in ('reset','u0','dual_transfer','scale_v3','dmp_v2','v16'))):
                return super()._tail_progress(log, offset)
            with self.lock:
                offset, fields = observe(self.root, self.job, log, offset)
                if fields:
                    self.update(**fields)
            return offset

        def slot_query(self):
            with self.lock:
                job = self.job
                dryer = str(job.get('demo_id', '')).startswith('RB') and job.get('strategy')==STRATEGY
                if job.get('strategy')==STRATEGY:
                    dryer = dryer or execution_row(job).get('family') in ('scale_v3','dmp_v2','v16')
                u0 = job.get('demo_id') in COUNTS and job.get('strategy')==STRATEGY
                last = job.get('last_result') or {}
                failure = last.get('failure_diagnostics') or {}
                return dict(busy=self.active(), state=job.get('state', 'IDLE'),
                            physical_state=self.backend.physical_status().get('state', 'UNKNOWN'),
                            current_payload_state=(job.get('payload_state', 'UNKNOWN') if dryer
                                                   else job.get('payload_state','UNKNOWN') if u0 else active_state(self.root)),
                            payload_source='RUN_EVIDENCE' if dryer else 'RUN_EVIDENCE' if u0 else 'SHARED_LEDGER',
                            controller_health='CHECKED_ON_START',
                            stage=job.get('stage', ''), run_id=job.get('run_id', ''),
                            block_id=job.get('demo_id', ''), payload_state=job.get('payload_state', 'UNKNOWN'),
                            milestones=job.get('slot_events', []),
                            code=(job.get('result') or {}).get('code', ''),
                            last_failed_run_id=last.get('run_id', ''),
                            last_failure_code=failure.get('code', ''),
                            recovery_blocker=job.get('recovery_blocker', ''),
                            transport_handoff_ready=False)

        def _run_and_finalize(self, definition):
            if definition['strategy']!=STRATEGY:
                return super()._run_and_finalize(definition)
            try:
                self._run(definition)
            finally:
                self._finalize_slot()

        def recover(self, body, *, automatic=False):
            # Automatic and manual reset use the same release proof. No motion retry.
            with self.lock:
                job = self.job
                dual = job.get('demo_id') in ('RAWU0-08','RAWU0-09')
                if ((not dual and job.get('strategy') != STRATEGY)
                        or job.get('state') != 'RECOVERY_REQUIRED' or body.get('payload_only') is True):
                    return super().recover(body, automatic=automatic)
                if body.get('confirmation')!='RESET_FAILED_DEMO':
                    raise ValueError('RESET_CONFIRMATION_REQUIRED')
                if body.get('expected_run_id', job['run_id']) != job['run_id']:
                    raise RuntimeError('TASK_CHANGED_REFRESH_STATUS')
                if self.thread and self.thread.is_alive() or self.child and self.child.poll() is None:
                    raise RuntimeError('EXECUTOR_STILL_ACTIVE_USE_STOP_FIRST')
                result = job.setdefault('result', dict(success=False, code='EXECUTOR_EXITED_WITHOUT_RESULT',
                                                     terminal_state='RECOVERY_REQUIRED'))
                recovery = result.setdefault('recovery', {})
                terminal = Path(job['output'])/'slot-terminal.json'
                try:
                    if dual:
                        import uuid
                        from ares_r.ros_dual_stop import verify_dual_stop
                        token = uuid.uuid4().hex
                        directory = terminal.parent/'stop-proof'/token
                        directory.mkdir(parents=True)
                        proof = verify_dual_stop(self.root, directory, token)
                        states = {side:proof['arms'][side]['state'] for side in ('left','right')}
                        recovery.update(stop_states=states, stop_evidence=proof['evidence_uri'])
                        if proof['verified'] is not True or any(v!='STOP_CONFIRMED' for v in states.values()):
                            raise RuntimeError('DUAL_STOP_UNCONFIRMED '+str(states))
                    reply = super().recover(body, automatic=automatic)
                except Exception as error:
                    recovery.update(entry_release='HELD', blocker=str(error))
                    self.update(result=result, recovery_blocker=str(error))
                    _atomic_json(terminal,job)
                    raise
                # super swaps self.job on reset. Persist the original failed run.
                released = isinstance(reply, dict) and reply.get('ok') is True and self.job is not job
                recovery.update(entry_release='RELEASED' if released else 'UNCONFIRMED', blocker='')
                job['recovery_blocker']=''
                _atomic_json(terminal,job)
                return reply

        def _finalize_slot(self):
            child = self.child
            if child is not None and child.poll() is None:
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            with self.lock:
                child_running = self.child is not None and self.child.poll() is None
                if not child_running:
                    self.child = self.thread = self.token = None
                if self.job.get('state') not in TERMINAL:
                    self.update(state='RECOVERY_REQUIRED', stage='EXECUTOR_EXITED_WITHOUT_RESULT',
                                result=dict(success=False,code='EXECUTOR_EXITED_WITHOUT_RESULT',
                                            terminal_state='RECOVERY_REQUIRED',motion_dispatched=None))
                terminal = Path(self.job['output']) / 'slot-terminal.json'
                _atomic_json(terminal, self.job)
                if self.job.get('state') != 'RECOVERY_REQUIRED':
                    return
                if child_running:
                    result = self.job.get('result', {})
                    result.setdefault('recovery',{}).update(entry_release='HELD',blocker='EXECUTOR_STILL_ACTIVE_USE_STOP_FIRST')
                    self.update(result=result,recovery_blocker='EXECUTOR_STILL_ACTIVE_USE_STOP_FIRST')
                    _atomic_json(terminal,self.job)
                    return
                try:
                    self.recover(dict(confirmation='RESET_FAILED_DEMO',
                                      expected_run_id=self.job['run_id']), automatic=True)
                except Exception as error:
                    self.update(recovery_blocker=str(error))

        def _run(self, definition):
            if definition['strategy']!=STRATEGY:
                return super()._run(definition)
            with self.lock:
                self.job['execution_build'] = '20261215.04.2'
            from ares_r.motion.mirror_native import snapshot
            from ares_r.demos.console_payload import status as payload_status
            out=Path(self.job['output']);worker=out/'native-run'
            goal=json.loads((out/'authorization.json').read_text())
            row=resolve(goal)
            pre=row.get('mode')=='PRE_V1'
            if pre:
                self.update(execution_mode='PRE_V1',execution_build='PRE_V1')
            elif row['family']=='dryer':
                self.update(execution_build='B2.0-RC2')
            if row['family'] == 'dual_transfer':
                self._run_dual_transfer(row, out, worker)
                return
            sid=''
            ledger = row['family']=='dmp'
            reset = row['family']=='reset'
            u0 = row['family']=='u0'
            scale = row['family']=='scale_v3'
            sieve = row['family']=='dmp_v2'
            v16 = row['family']=='v16'
            candidate = scale or sieve
            try:
                self.event('PREFLIGHT','START')
                self.check_cancelled()
                if u0:
                    profile=load_u0_profile(self.root,row['ros_code'])
                    _atomic_json(out/'u0-profile.json',profile)
                if scale:
                    _atomic_json(out/'scale-profile.json',profile_for(self.root,row))
                if sieve:
                    from d_pre import profile as load_d_pre
                    config=(load_d_pre if pre else load_dmp_v2_profile)(self.root,row)
                    _atomic_json(out/'dmp-v2-profile.json',config)
                    if row['ros_code'] in ('RD2F0','RD2P0'):
                        from d2_sieve import record_pre,current_pre
                        if pre:
                            record_pre(self.root,row['ros_code'],config)
                        else:
                            current_pre(self.root,row['ros_code'],config)
                from tcp_transition import admit
                tcp_readbacks = admit(self.root, row)
                import fcntl
                with open('/tmp/ares-r-right-servo.lock','a') as lease:
                    try:
                        fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError as error:
                        raise RuntimeError('RIGHT_NATIVE_OWNER_ACTIVE') from error
                    fcntl.flock(lease,fcntl.LOCK_UN)
                actual=(tcp_readbacks['right'] if tcp_readbacks is not None
                        else snapshot(self.root/'native/jaka_joint_mirror','right'))
                if actual.get('controller_health_passed') is not True:
                    raise RuntimeError('RIGHT_CONTROLLER_HEALTH_UNVERIFIED')
                self.check_cancelled()
                if ledger:
                    tool=hashlib.sha256(json.dumps([actual['tool_id'],actual['tool_mm_rad']],
                                                  separators=(',',':')).encode()).hexdigest()
                    sid=bind(self.root,row,goal.get('payload_session_id',''),self.job['run_id'],tool,str(out))
                initial_payload = ('PICK_IN_PROGRESS' if row['action']=='F' else
                                   'HELD_CONFIRMED' if ledger else 'UNKNOWN')
                if u0:
                    self.update(state='RUNNING',execution_build=U0_BUILD,payload_state='UNKNOWN')
                else:
                    self.update(state='RUNNING',payload_state=initial_payload,payload_session_id=sid)
                worker_name='u14_worker.py' if u0 else 'approach_only.py' if pre else 'run_native.py'
                if v16:
                    self.update(execution_build=V16_BUILD)
                    worker_name='v16_worker.py'
                if row['family']=='dryer':
                    worker_name='b_rc2_pre.py' if pre else 'b_rc2_worker.py'
                if sieve and not pre and row['ros_code']=='RD1F0':
                    from d1_trial import BUILD as d1_build
                    self.update(execution_build=d1_build)
                if sieve and not pre and row['ros_code']=='RD1P0':
                    from d1_place import BUILD as d1_place_build
                    self.update(execution_build=d1_place_build)
                if sieve and not pre and row['ros_code'] in ('RD2F0','RD2P0'):
                    from d2_sieve import build_for
                    d2_build=build_for(row['ros_code'])
                    self.update(execution_build=d2_build)
                if sieve and pre:
                    from d_pre import BUILD
                    self.update(execution_build=BUILD)
                    worker_name='d_pre_worker.py'
                if row['ros_code'] in ('RC0F0','RC0P0'):
                    c0_build=row['ros_code']+'-3.4.0-rc3'
                    self.update(execution_build=c0_build)
                    worker_name='c0_rc3_pre.py' if pre else 'c0_rc3_worker.py'
                self.command([sys.executable,str(HERE/worker_name),row['ros_code'],str(self.root),'pre' if pre else 'execute'],
                             'execute',timeout=480,env_extra={'ARES_DRYER_RUN_OUTPUT':str(worker)})
                self.check_cancelled()
                result=json.loads((worker/'result.json').read_text())
                if row['ros_code'] in ('RC0F0','RC0P0') and result.get('runner_build') != c0_build:
                    raise RuntimeError('SCALE_C0_BUILD_PROOF_MISSING')
                if pre:
                    if sieve and result.get('runner_build')!=BUILD:
                        raise RuntimeError('DMP_PRE_BUILD_PROOF_MISSING')
                    from approach_only import proof as verify_pre
                    receipt=verify_pre(result,goal,row,worker)
                    self.check_cancelled()
                    if sieve and row['ros_code'] in ('RD2F0','RD2P0'):
                        record_pre(self.root,row['ros_code'],config,out.name)
                        self.check_cancelled()
                    self.update(state='SUCCEEDED',stage=receipt['terminal_state'],result=receipt,
                                payload_state=receipt['payload_state'],completed_at_unix=time.time())
                    return
                expected=(row['terminal_state'] if reset or candidate or v16 else U0_TERMINAL if u0 else
                          'HOLD_LOWER_CENTER' if row['action']=='F' else 'COMPLETED')
                if result.get('state')!=expected or result.get('function')!=row['native_code']:
                    raise RuntimeError('NATIVE_TERMINAL_PROOF_MISSING')
                if reset and (result.get('success') is not True or result.get('terminal_pose')!=row['pose_id']):
                    raise RuntimeError('RESET_ARRIVAL_UNVERIFIED')
                if row['action']=='F' and result.get('success') is not True:
                    raise RuntimeError('U0_ARRIVAL_UNVERIFIED' if u0 else 'FETCH_HOLD_UNVERIFIED')
                if row['family']=='dryer' and (result.get('runner_build')!='B2.0-RC2' or
                        result.get('success') is not True or not result.get('final_arrival') or
                        result.get('terminal_pose')!='right/lower_center' or
                        result.get('grip_hold_verified' if row['action']=='F' else 'release_verified') is not True):
                    raise RuntimeError('DRYER_V2_PROOF_MISSING')
                if u0:
                    validate_result(result,goal,out.name)
                if sieve and row['ros_code'] in ('RD2F0','RD2P0') and (
                        result.get('runner_build')!=d2_build or
                        result.get('grip_hold_verified' if row['action']=='F' else 'release_verified') is not True):
                    raise RuntimeError('DMP_V2_D2_PROOF_MISSING')
                if sieve and row['ros_code']=='RD1F0' and (
                        result.get('runner_build')!=d1_build or result.get('grip_hold_verified') is not True):
                    raise RuntimeError('DMP_V2_FETCH_PROOF_MISSING')
                if sieve and row['ros_code']=='RD1P0' and (
                        result.get('runner_build')!=d1_place_build or result.get('release_verified') is not True):
                    raise RuntimeError('DMP_V2_PLACE_PROOF_MISSING')
                if candidate and (result.get('success') is not True or result.get('terminal_pose')!='right/lower_center'
                                  or result.get('payload_state') != ('HELD_CONFIRMED' if row['action']=='F' else 'RELEASED_CONFIRMED')):
                    raise RuntimeError('CANDIDATE_TERMINAL_PROOF_UNVERIFIED')
                if v16:
                    verify_v16(result,goal,out.name)
                if row['action']=='P' and not candidate and not v16 and (result.get('terminal_pose')!='right/lower_center' or
                        not any(e.get('stage')=='PLACE_RELEASE_RETREAT_LOWER_CENTER' and e.get('state')=='PASS'
                                for e in result.get('events',[]))):
                    raise RuntimeError('PLACE_RELEASE_EXIT_UNVERIFIED')
                proof=dict(native=result,success=True,code='BLOCK_COMPLETED',terminal_state=expected,
                           payload_session_id=sid,evidence_uri=str(worker/'result.json'),
                           transport_handoff_ready=False)
                if ledger:
                    proof['payload_state']=finish(self.root,sid,row['action'],True,proof)
                elif reset:
                    proof['payload_state']='UNKNOWN'
                else:
                    proof['payload_state']='HELD_CONFIRMED' if row['action']=='F' else 'RELEASED_CONFIRMED'
                self.update(state='SUCCEEDED',stage=expected,result=proof,
                            payload_state=proof['payload_state'],completed_at_unix=time.time())
            except Exception as error:
                stopped=self.cancel.is_set()
                raw=out/'execute.log'
                detail=raw.read_text(errors='replace') if raw.is_file() else str(error)
                child_result={}
                if (worker/'result.json').is_file():
                    try: child_result=json.loads((worker/'result.json').read_text())
                    except ValueError: pass
                stage=child_result.get('stage') or self.job.get('stage')
                primary=child_result.get('error') or str(error)
                if child_result.get('controller_error_code'):
                    primary += '\nCONTROLLER_NOT_HEALTHY errcode=' + str(child_result['controller_error_code'])
                if 'withdraw_flow' in primary:
                    # This native process writes the actual failure immediately
                    # before the CalledProcessError from its Python parent.
                    primary += '\n' + detail.rsplit('"stage": "LIFT_WITHDRAW_AND_LOWER_CENTER"',1)[-1]
                diag=classify(primary,stage=stage,log_path=str(raw),
                              operator_stopped=stopped).as_dict()
                if not stopped and row['ros_code'] in ('RC0F0','RC0P0') and primary == 'SCALE_C0_BUILD_PROOF_MISSING':
                    diag.update(code=primary, message='筛网执行版本与本次请求不符，请核对本次回执')
                if diag['code']=='UNKNOWN_FAILURE' and not stopped and stage=='RELEASE':
                    diag.update(code='GRIPPER_RELEASE_UNCERTAIN',message='开爪阶段未收到完整确认')
                if (diag['code']=='UNKNOWN_FAILURE' and not stopped and
                        any(event['stage']=='GRIPPER_RELEASE_CONFIRMED' and event['state']=='CONFIRMED'
                            for event in self.job.get('slot_events',[]))):
                    diag.update(code='AFTER_RELEASE_FAILED',message='开爪后的流程中断，退出位置未确认')
                if diag['code']=='UNKNOWN_FAILURE':
                    match=re.search(r'\b(?:ARES_TCP_|DMP_V2_|SCALE_|CANDIDATE_|SLOT_|RESET_|U0_|V16_|PAYLOAD_|HELD_TRAY_|EXCLUSIVE_HELD_|RIGHT_CONTROLLER_|GRIPPER_|DETECTION_|EPIC_)[A-Z0-9_]+\b',primary)
                    if match: diag.update(code=match[0],message=primary if candidate or u0 or v16 else match[0])
                if not stopped and row['family']=='dryer':
                    from dryer_proof import vision_reason
                    from b_review import diagnostic
                    reason=diagnostic(primary) or vision_reason(worker,stage)
                    if reason:
                        diag.update(code=reason[0],message=reason[1])
                if not stopped and diag['code']=='UNKNOWN_FAILURE' and (pre or row['family']=='dryer'):
                    diag.update(code='PRE_ONLY_FAILURE' if pre else 'DRYER_STAGE_FAILED', message=primary[-600:])
                confirmed = [event for event in self.job.get('slot_events',[]) if event['state']=='CONFIRMED']
                last = confirmed[-1]['stage'] if confirmed else 'UNKNOWN'
                code = row['ros_code']
                label = ('B'+str(row['slot'])+(' 取料' if row['action']=='F' else ' 放料')) if code.startswith('RB') else code
                diag.update(phase=stage or 'UNKNOWN', reason=diag['message'], raw=primary[:2048],
                            last_confirmed=last, request_id=self.job.get('request_id'), run_id=self.job.get('run_id'))
                diag['message'] = label+'｜'+diag['message']+'｜最后确认 '+last
                if any(e['stage']=='GRIPPER_RELEASE_CONFIRMED' for e in confirmed):
                    diag['message'] += '｜夹爪已打开，请先核对物料，勿重复放料'
                elif stage=='RELEASE':
                    diag['message'] += '｜松爪结果未确认，请核对夹指与物料，勿重复放料'
                if self.slot_dispatch or (self.child is not None and self.child.poll() is None):
                    try: self.backend.operations_stop()
                    except Exception as stop_error: diag['stop_error']=str(stop_error)
                uncertain=bool(self.slot_dispatch)
                proof=dict(success=False,code=diag['code'],motion_dispatched=uncertain,terminal_state='RECOVERY_REQUIRED' if uncertain else 'STOPPED' if stopped else 'FAULT',
                           payload_session_id=sid,failure=diag,evidence_uri=str(out),transport_handoff_ready=False)
                if sid:
                    try: proof['payload_state']=finish(self.root,sid,row['action'],False,proof,dispatched=uncertain)
                    except Exception as ledger_error:
                        proof.update(payload_state='UNCERTAIN',ledger_error=str(ledger_error),terminal_state='RECOVERY_REQUIRED')
                elif (candidate or v16) and child_result.get('payload_state')=='RELEASED_CONFIRMED':
                    proof['payload_state']='RELEASED_CONFIRMED'
                elif any(e['stage']=='GRIPPER_RELEASE_CONFIRMED' for e in confirmed):
                    proof['payload_state']='GRIPPER_OPEN_CONFIRMED'
                else:
                    proof['payload_state']=(payload_status(self.root)['state'] if ledger
                                            else 'UNCERTAIN' if uncertain else 'UNKNOWN')
                self.update(state=proof['terminal_state'],stage=stage,error=diag['message'],
                            failure_diagnostics=diag,result=proof,
                            payload_state=proof['payload_state'],
                            completed_at_unix=time.time())


        def _run_dual_transfer(self, row, out, worker):
            from dual_transfer import read_profile

            self.update(state='PREPARING', stage='DUAL_DIRECT_PREFLIGHT')
            try:
                self.check_cancelled()
                read_profile(self.root)
                from tcp_transition import admit
                admit(self.root, row)
                self.check_cancelled()
                self.update(state='RUNNING')
                self.command([sys.executable, str(HERE/'dual_transfer_direct.py'),
                              '--site', str(self.root), '--output', str(worker),
                              '--owned-block', row['ros_code'], '--authorization',
                              str(out/'authorization.json')], 'execute')
                actual = json.loads((worker/'result.json').read_text())
                if (actual.get('success') is not True
                        or actual.get('terminal_state') != row['terminal_state']
                        or actual.get('pointcloud_scanned') is not False
                        or [stage.get('label') for stage in actual.get('stages', ())]
                            != row['stage_labels']
                        or any(stage.get('arrival',{}).get(arm,{}).get('passed') is not True
                               for stage in actual['stages'] for arm in ('left','right'))):
                    raise RuntimeError('DUAL_TRANSFER_TERMINAL_PROOF_MISSING')
                self.update(state='SUCCEEDED', stage=row['terminal_state'], completed_at_unix=time.time(),
                            result=dict(actual, code='BLOCK_COMPLETED', evidence_uri=str(worker/'result.json')))
            except Exception as error:
                attempt = (worker/'dispatch-attempt.json').is_file()
                proof = worker/'result.json'
                actual = json.loads(proof.read_text()) if proof.is_file() else {}
                message = actual.get('error') or str(error)
                reason = re.search(r'\b(?:DIRECT|DUAL|PAIR|HARD_PATH|BASE|ARM_CHANGED|SCENE)_[A-Z0-9_]+\b', message)
                recovery=actual.get('recovery') or {}
                stages=actual.get('stages') or []
                final=stages[-1] if stages else {}
                rolled_back=(message.startswith('DIRECT_ROLLED_BACK_TO_STOW:')
                             and (recovery.get('rollback') or {}).get('completed') is True
                             and final.get('label')=='ROLLBACK_TO_STOW'
                             and all(final.get('arrival',{}).get(arm,{}).get('passed') is True
                                     for arm in ('left','right')))
                state = ('RECOVERY_REQUIRED' if attempt and not rolled_back else
                         'STOPPED' if self.cancel.is_set() else 'FAULT')
                if state=='RECOVERY_REQUIRED':
                    recovery['entry_release']='PENDING'
                    (worker/'stop.request').write_text('OPERATOR_STOP\n')
                stage=recovery.get('active_stage') or self.job.get('stage','DUAL_DIRECT_PREFLIGHT')
                code=reason[0] if reason else 'DUAL_TRANSFER_FAILED'
                diagnostics=dict(state='FAILED',code=code,message=message,stage=stage,
                                 phase=stage,reason=message,log_path=str(out/'execute.log'))
                self.update(state=state, stage=stage, error=message,
                            failure_diagnostics=diagnostics, completed_at_unix=time.time(),
                            result=dict(success=False, terminal_state=state, error=message,
                                        code=code, failure=diagnostics,
                                        motion_dispatched=attempt, recovery=recovery,
                                        evidence_uri=str(proof if proof.is_file() else out)))

    return SlotConsole
