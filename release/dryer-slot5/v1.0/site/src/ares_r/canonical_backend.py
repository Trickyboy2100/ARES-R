"""Canonical in-process owner and small localhost JSON RPC boundary."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .cli import load_config
from .runtime_identity import runtime_identity
from .scene_aware_dispatch import SceneAwareDispatcher


class CanonicalBackend:
    def __init__(self,config,root="."):
        self.started=time.monotonic();self.root=root
        self.dispatcher=SceneAwareDispatcher(config)
        self._physical_guard=threading.Lock();self._physical_process=None;self._physical_stream=None
        self._physical_pty=None;self._base_running=False
        self._physical_abort_path=None
        self._base_cancelled=False
        self._physical_state={"state":"IDLE"}
        from .demos.roundtrip_launcher import RoundtripLauncher
        self.roundtrip=RoundtripLauncher(root)
        from .motion.physical_command_ledger import PhysicalCommandLedger
        self._commands=PhysicalCommandLedger(root)
        # Restore a lost console owner before accepting any new control RPC.
        from .demos.console import DemoConsole
        self._demo_console=DemoConsole(self)
        # Recover completed evidence, never resume a physical operation on restart.
        evidence = Path(root) / 'worklog/evidence/operations-execution'
        completed = sorted(evidence.glob('*/live/execution_result.json'), key=lambda path:path.stat().st_mtime_ns)
        if completed:
            from .motion.execution_feedback import execution_feedback
            output = completed[-1].parent.parent
            feedback = execution_feedback(output)
            self._physical_state = dict(feedback, state='LAST_COMPLETED',
                output=str(output), recovered_evidence_only=True)
    def system_info(self):
        task=self.task_status()
        value=runtime_identity(self.root,started_monotonic=self.started,
                               active_scheme=task.get("scheme_id"))
        value["supervised_task"]=self.physical_status();return value
    def physical_status(self):
        with self._physical_guard:
            if self._physical_process is not None:
                code=self._physical_process.poll()
                if code is not None:
                    self._physical_state.update(state="SUCCEEDED" if code==0 else "FAULT",
                                                returncode=code,completed_at_unix=time.time())
                    self._physical_process=None
                    if self._physical_stream is not None:self._physical_stream.close()
                    self._physical_stream=None
                    if self._physical_pty is not None: os.close(self._physical_pty)
                    self._physical_pty=None
                    self._physical_abort_path=None
                    if self._physical_state.get('output'):
                        from .motion.execution_feedback import execution_feedback
                        if self._physical_state.get('mode')=='MANUAL_POSE':
                            path=Path(self._physical_state['output'])/'result.json'
                            result=json.loads(path.read_text()) if path.exists() else {}
                            self._physical_state.update(execution_result={'target_reached':result.get('success') is True},manual_result=result)
                        else:
                            self._physical_state.update(execution_feedback(
                                self._physical_state['output'], self._physical_state.get('log')))
                        if code==0 and not (self._physical_state.get('execution_result') or {}).get('target_reached'):
                            self._physical_state.update(state='FAULT',failure_reason='ARRIVAL_PROOF_MISSING')
            if self._physical_state.get('command_id') and self._physical_state.get('state') in ('SUCCEEDED','FAULT'):
                self._command_ledger().update(self._physical_state['command_id'],
                    'COMPLETED' if self._physical_state['state']=='SUCCEEDED' else 'UNCERTAIN',self._physical_state)
            if self._physical_state.get('mode')=='PICK_RESET_TIMING':
                status=Path(self._physical_state['study_output'])/'status.json'
                if status.is_file():
                    study=json.loads(status.read_text());self._physical_state.update(current_stage=study.get('stage'),study_state=study.get('state'),study_elapsed_s=study.get('elapsed_s'),study_error=study.get('error'))
                if self._physical_state.get('state')=='SUCCEEDED' and (not status.is_file() or study.get('state')!='COMPLETED'):
                    self._physical_state.update(state='FAULT',failure_reason='pick/reset completion missing')
            if self._physical_state.get('mode') == 'JOINT_MIRROR':
                path = Path(self._physical_state['output']) / 'mirror-status.json'
                if path.exists():
                    self._physical_state['mirror'] = json.loads(path.read_text())
                from .demos.failure_summary import failure_summary
                self._physical_state['failure_summary'] = failure_summary(self._physical_state)
                self._physical_state['elapsed_s'] = max(0, self._physical_state.get(
                    'completed_at_unix', time.time()) - self._physical_state['started_at_unix'])
            return dict(self._physical_state)

    def manual_gripper(self, body):
        from .motion.manual_gripper import command
        if body.get('operation', 'read') == 'set':
            if not body.get('command_id'):
                raise ValueError('manual gripper command_id required')
            return self._dispatch_once('manual_gripper', body, lambda b: command(self, b))
        return command(self, body)

    def joint_mirror(self, body):
        return self._dispatch_once('joint_mirror', body, self._joint_mirror_once)

    def _joint_mirror_once(self, body):
        source, destination = body.get('source_arm'), body.get('destination_arm')
        match_tcp = body.get('match_tcp', True)
        if not isinstance(match_tcp, bool):
            raise ValueError('match_tcp must be boolean')
        if {source, destination} != {'left', 'right'}:
            raise ValueError('mirror requires different left/right arms')
        if body.get('authorization') != 'MIRROR %s FROM %s' % (destination.upper(), source.upper()):
            raise PermissionError('explicit mirror authorization required')
        self.roundtrip.check_physical_access(body)
        self.physical_status()
        if self._console().active():
            raise RuntimeError('Demo控制台正在执行任务')
        root = Path(self.root).resolve()
        if not (root / 'native/jaka_joint_mirror').is_file():
            raise RuntimeError('MIRROR_NATIVE_NOT_INSTALLED')
        with self._physical_guard:
            if self._base_running or self._physical_process is not None:
                raise RuntimeError('another physical operation is active')
        scene = self.dispatcher.scene_status()
        if scene.get('attachment_revision'):
            raise ValueError('镜像任务尚未接入当前持物模型')
        if scene['state'] != 'READY':
            scene = self.scene_scan(force=True, active_arm=destination)
        # The owned mirror worker reads both controllers via isolated native
        # snapshots before solving. Do not precede it with the legacy SDK batch.
        telemetry = {'arms': {}}
        with self._physical_guard:
            self.roundtrip.check_physical_access(body)
            if self._base_running or self._physical_process is not None or self._console().active():
                raise RuntimeError('another physical operation is active')
            output = root / 'worklog/evidence/operations-execution' / ('mirror-' + str(time.time_ns()))
            output.mkdir(parents=True)
            request = dict(root=str(root), source_arm=source, destination_arm=destination,
                           match_tcp=match_tcp,
                           telemetry=telemetry, scene_dir=scene['scene_dir'],
                           scene_snapshot_id=scene['scene_snapshot_id'],
                           central_exclusion_enabled=self.dispatcher.operations.read()['policy']['central_exclusion'])
            request_path = output / 'request.json'
            request_path.write_text(json.dumps(request, indent=2))
            log = output / 'runner.log'
            stream = log.open('x')
            try:
                process = subprocess.Popen([sys.executable, str(root / 'scripts/run_joint_mirror.py'),
                    '--request', str(request_path), '--output', str(output)], cwd=root,
                    env=dict(os.environ, PYTHONPATH=str(root / 'src')),
                    stdout=stream, stderr=subprocess.STDOUT)
            except BaseException:
                stream.close()
                raise
            self._physical_process, self._physical_stream = process, stream
            self._physical_abort_path = output / 'stop.request'
            self._physical_state = dict(state='RUNNING', mode='JOINT_MIRROR',
                source_arm=source, destination_arm=destination, pid=process.pid,
                output=str(output), log=str(log), started_at_unix=time.time())
            self.dispatcher.scene_invalidate('JOINT_MIRROR_OPERATION_STARTED')
            return dict(self._physical_state)

    def start_pick_reset_timing(self,body):
        self.roundtrip.check_physical_access(body)
        return_only=body.get('return_only') is True
        hold_only=body.get('hold_after_lift') is True
        task_id=body.get('task_demo_id')
        if hold_only and (task_id!='right_arm_shaiwang_pick_reset_v1' or return_only):
            raise ValueError('hold230 is restricted to the sift task')
        if task_id is not None:
            from .manipulation.task_contract import TASK_ID,verify_task,task_sender
            if task_id!=TASK_ID or return_only:raise ValueError('unsupported task or recovery request')
        expected_auth=('RIGHT SHAIWANG STAGE1 PICK RESET' if task_id else ('RIGHT PICK RESET RETURN' if return_only else 'RIGHT PICK RESET TIMING'))
        if hold_only:expected_auth='RIGHT SIFT PICK LIFT230 HOLD'
        if body.get('authorization')!=expected_auth or body.get('onsite_observer_confirmed') is not True:
            raise PermissionError('explicit supervised stationary pick/reset authorization required')
        root=Path(self.root).resolve();prepared=Path(body['prepared']).resolve()
        if root/'worklog/evidence' not in prepared.parents or not (prepared/'native-manifest.json').is_file():
            raise ValueError('prepared native evidence under canonical root required')
        if task_id:verify_task(prepared,root);task_sender(root)
        output=prepared/('hold-execution' if hold_only else 'return-execution' if return_only else 'execution')
        stop=prepared/('timing-hold-stop.request' if hold_only else 'timing-return-stop.request' if return_only else 'timing-stop.request')
        if output.exists() or stop.exists():raise ValueError('candidate already used or stopped')
        if return_only:
            prior=json.loads((prepared/'execution/status.json').read_text())
            if prior.get('state')!='FAULT' or prior.get('stage')!='VERIFY_AFTER_LIFT_PARALLEL':
                raise ValueError('return requires interrupted post-lift checkpoint')
        self.physical_status()
        with self._physical_guard:
            if self._base_running or self._physical_process is not None:raise RuntimeError('another physical operation active')
            log=prepared/('timing-return-runner.log' if return_only else 'timing-runner.log');stream=log.open('x')
            runner='run_task_pick_reset_timing.py' if task_id else 'run_pick_reset_timing.py'
            runner_auth='RIGHT PICK RESET TIMING' if task_id else body['authorization']
            if hold_only:
                from .manipulation.task_contract import TCP3_ID10_CANDIDATE
                binding=json.loads((prepared/'task-binding.json').read_text())
                runner=('run_sift_fetch_hold_id10_native.py' if binding.get('candidate')==TCP3_ID10_CANDIDATE
                        else 'run_sift_lift_hold.py')
                runner_auth=expected_auth
            argv=[sys.executable,str(root/'scripts'/runner),'--prepared',str(prepared),'--output',str(output),'--authorization',runner_auth,'--onsite-observer-confirmed']
            if return_only:argv.append('--return-only')
            try:self._physical_process=subprocess.Popen(argv,cwd=root,stdout=stream,stderr=subprocess.STDOUT,env=dict(os.environ,PYTHONPATH=str(root/'src')))
            except BaseException:stream.close();raise
            self._physical_stream=stream;self._physical_abort_path=stop
            self._physical_state=dict(state='RUNNING',mode='PICK_RESET_TIMING',task_demo_id=task_id,hold_after_lift=hold_only,pid=self._physical_process.pid,log=str(log),study_output=str(output),started_at_unix=time.time())
            return dict(self._physical_state)

    def _command_ledger(self):
        from .motion.physical_command_ledger import PhysicalCommandLedger
        if not hasattr(self,'_commands'):self._commands=PhysicalCommandLedger(self.root)
        return self._commands
    def _dispatch_once(self,kind,body,invoke):
        token=body.get('command_id')
        if not token:return invoke(body)
        fresh,record=self._command_ledger().reserve(token,kind,body)
        if not fresh:
            return dict(record.get('result') or {},command_id=token,dispatch_state=record['state'],duplicate_suppressed=True)
        try:
            result=invoke(body);self._physical_state['command_id']=token
            result=dict(result,command_id=token)
            self._command_ledger().update(token,'COMPLETED' if result.get('state')=='SUCCEEDED' else 'DISPATCHED',result)
            return result
        except BaseException as exc:
            self._command_ledger().update(token,'UNCERTAIN',{'error':str(exc)});raise
    def roundtrip_command_status(self,body):return self._command_ledger().read(body['command_id'])
    def saved_pose_catalog(self):
        from .motion.saved_pose_controls import catalog
        return catalog(self.root)
    def saved_pose_prepare(self,body):
        from .motion.saved_pose_controls import prepare
        return prepare(self,body)
    def saved_pose_capture(self,body):
        from .motion.saved_pose_controls import capture
        return capture(self,body)
    def manual_pose_prepare(self,body):
        from .motion.manual_pose_backend import prepare
        return prepare(self,body)
    def manual_pose_execute(self,body):
        from .motion.manual_pose_backend import execute
        return self._dispatch_once('manual_pose_execute',body,lambda b:execute(self,b))
    def motion_execute(self,body):return self._dispatch_once('motion_execute',body,self._motion_execute_once)
    def _motion_execute_once(self, body):
        """Start the existing supervised runner; preserve all its preflight gates."""
        self.roundtrip.check_physical_access(body)
        import pty
        if body.get('authorization') != 'RIGHT SCENE_AWARE SUPERVISED' or body.get('onsite_observer_confirmed') is not True:
            raise PermissionError('supervised authorization and on-site observer required')
        handle = self.dispatcher.motion_preview(body['plan_id'])
        if handle['arm'] != 'right' or not handle.get('execution_package_ready'):
            raise ValueError('a ready right-arm execution package is required')
        if body.get('trajectory_hash') != handle['trajectory_hash']:
            raise ValueError('previewed trajectory hash mismatch')
        self.physical_status()
        with self._physical_guard:
            self.roundtrip.check_physical_access(body)
            if self._base_running or self._physical_process is not None:
                raise RuntimeError('another physical operation is active')
            root = Path(self.root).resolve()
            stamp = str(time.time_ns())
            output = root / 'worklog/evidence/operations-execution' / stamp
            log = root / 'logs' / ('operations-' + stamp + '.log')
            log.parent.mkdir(parents=True, exist_ok=True)
            abort_path = root / 'logs' / ('operations-' + stamp + '.abort')
            master, slave = pty.openpty()
            stream = log.open('x')
            try:
                self._physical_process = subprocess.Popen([sys.executable,
                    str(root / 'scripts/run_scene_aware_supervised.py'), '--plan-id', body['plan_id'],
                    '--execute', '--authorization', body['authorization'],
                    '--onsite-observer-confirmed', '--output', str(output)], cwd=root,
                    env=dict(os.environ, PYTHONPATH=str(root / 'src'),
                             ARES_R_ABORT_FILE=str(abort_path)), stdin=slave,
                    stdout=stream, stderr=subprocess.STDOUT)
            except BaseException:
                os.close(master); stream.close(); raise
            finally: os.close(slave)
            self._physical_pty = master; self._physical_stream = stream
            self._physical_abort_path = abort_path
            self._physical_state = {'state': 'RUNNING', 'mode': 'SUPERVISED_MOTION',
                'pid': self._physical_process.pid, 'plan_id': body['plan_id'],
                'trajectory_hash': body['trajectory_hash'], 'log': str(log),
                'output': str(output), 'started_at_unix': time.time()}
            return dict(self._physical_state)

    def operations_stop(self):
        if hasattr(self,'_demo_console'):self._demo_console.request_stop()
        # Additive cycle runner polls this latch during contact-native segments
        # too; WebUI/ART STOP must not only stop generic motion/base requests.
        cycle_root = Path(self.root) / 'worklog/runtime/right_arm_grasp_place_roundtrip_v1'
        if ((cycle_root / 'active.json').exists() or
                self.roundtrip._running(self.roundtrip._meta())):
            (cycle_root / 'stop.request').write_text('CANONICAL_OPERATOR_STOP\n')
        self.physical_status()
        with self._physical_guard:
            if self._physical_abort_path is not None:
                self._physical_abort_path.write_text('OPERATOR_ABORT\n')
            if self._physical_pty is not None:
                os.write(self._physical_pty, b'B')
            base_running = self._base_running
            if base_running: self._base_cancelled=True
        if base_running:
            from .adapters.amr_http import AmrHttpBase
            AmrHttpBase(self.dispatcher.config['base']).stop()
        if self._physical_state.get('mode') == 'JOINT_MIRROR' and self._physical_process is not None:
            return dict(state='STOP_REQUESTED', software_abort_requested=True)
        result = self.dispatcher.motion_stop()
        return dict(result, software_abort_requested=True,
                    physical_estop_independent=True)

    def base_move(self,body):return self._dispatch_once('base_move',body,self._base_move_once)
    def _base_move_once(self, body):
        import math
        from .adapters.amr_http import AmrHttpBase
        from .motion.base_motion_observer import BaseMotionObserver, BaseObservation
        self.roundtrip.check_physical_access(body)
        if body.get('authorization') != 'MOVE BASE':
            raise PermissionError('explicit MOVE BASE authorization required')
        request = self.dispatcher.base_preview(body)
        self.physical_status()
        with self._physical_guard:
            self.roundtrip.check_physical_access(body)
            if self._base_running or self._physical_process is not None:
                raise RuntimeError('another physical operation is active')
            self._base_running = True
            self._base_cancelled = False
            self._physical_state = {'state':'RUNNING', 'mode':'BASE_RELATIVE', 'request':request}
        adapter = AmrHttpBase(self.dispatcher.config['base'])
        scene, motion = self.dispatcher.services()
        def sample():
            if self._base_cancelled: raise RuntimeError('operator stopped base motion')
            return BaseObservation.from_robot_status(adapter._request('GET', '/robot/status'))
        observer = BaseMotionObserver(sample, {})
        try:
            before = observer.capture()
            motion.invalidate_plans('BASE_MOVING'); scene.base_motion_started()
            adapter.move_relative(request['x_m'], request['y_m'], request['yaw_deg'],
                                  linear_mps=request['linear_mps'])
            result = observer.wait(before, expected_translation_m=math.hypot(request['x_m'],request['y_m']),
                                   expected_yaw_deg=request['yaw_deg'])
            scene.base_settled()
            self._physical_state = {'state':'SUCCEEDED','mode':'BASE_RELATIVE','result':result}
            return self._physical_state
        except BaseException:
            adapter.stop();scene.invalidate('BASE_MOVE_FAULT',required=True)
            self._physical_state = {'state':'FAULT','mode':'BASE_RELATIVE'}
            raise
        finally:
            with self._physical_guard: self._base_running=False
    def run_p39b(self,body):
        self.roundtrip.check_physical_access(body)
        expected="P39B AUTOALIGN TO HOLD ABOVE PLACE"
        if body.get("task_id")!="task.right_arm_autoalign_pick_center_preplace":
            raise ValueError("P3.9B endpoint accepts only the commissioned task")
        if body.get("authorization")!=expected or body.get("onsite_observer_confirmed") is not True:
            raise PermissionError("exact authorization and on-site observer confirmation required")
        with self._physical_guard:
            if getattr(self, '_base_running', False) or (self._physical_process is not None and self._physical_process.poll() is None):
                raise RuntimeError("a supervised task is already running")
            stamp=time.strftime("%Y%m%dT%H%M%S")
            root=Path(self.root).resolve()
            run_dir=root/"worklog/evidence/2026-09-29-p3-9b/runs"/("live_"+stamp)
            log_path=root/"logs"/("p39b_"+stamp+".log");log_path.parent.mkdir(parents=True,exist_ok=True)
            stream=log_path.open("x")
            command=[sys.executable,str(root/"scripts/run_p39b_supervised.py"),"--execute",
                     "--authorization",expected,"--onsite-observer-confirmed","--output",str(run_dir)]
            self._physical_process=subprocess.Popen(command,cwd=root,stdout=stream,
                stderr=subprocess.STDOUT,text=True,env=dict(os.environ,PYTHONPATH=str(root/"src")))
            self._physical_stream=stream
            self._physical_state={"state":"RUNNING","pid":self._physical_process.pid,
                "task_id":body["task_id"],"run_dir":str(run_dir),"log":str(log_path),
                "started_at_unix":time.time()}
            return dict(self._physical_state)
    def roundtrip_start(self,body):
        self.physical_status()
        with self._physical_guard:
            if self._base_running or self._physical_process is not None:
                raise RuntimeError('已有物理任务运行，无法启动完整流程')
            return self.roundtrip.start(body)
    def roundtrip_status(self):return self.roundtrip.status()
    def roundtrip_settings(self,body):
        self.physical_status()
        with self._physical_guard:
            if self._base_running or self._physical_process is not None:raise RuntimeError('physical resource busy')
            result=self.roundtrip.settings(body)
            self.dispatcher.scene_invalidate('TASK_TCP_OFFSET_CHANGED')
            return result
    def roundtrip_resume(self,body):
        with self._physical_guard:
            if self._base_running or self._physical_process is not None:raise RuntimeError('physical resource busy')
            return self.roundtrip.resume(body)
    def roundtrip_stop(self,body=None):
        self.roundtrip.stop(body)
        status=self.roundtrip.status()
        if status.get('execution_mode')=='SYNTHETIC_GPU_REPLAY':return status
        return self.operations_stop()
    def task_status(self):
        from .manipulation.roundtrip_job import canonical_status
        return canonical_status(self.root) or self.dispatcher.task_status()
    def robot_telemetry(self):
        from .motion.controller_read_lease import controller_read_lease
        # Explicit read only; page loads consume the last cache, never login.
        with controller_read_lease():
            result=self.dispatcher.robot_telemetry()
            self._robot_cache=result
            return result
    def scene_scan(self,*args,**kwargs):
        from .motion.controller_read_lease import controller_read_lease
        with controller_read_lease():return self.dispatcher.scene_scan(*args,**kwargs)
    def _console(self):
        if not hasattr(self,'_demo_console'):
            from .demos.console import DemoConsole
            self._demo_console=DemoConsole(self)
        return self._demo_console
    def demo_console_catalog(self):return self._console().catalog()
    def demo_console_status(self):
        from .demos.failure_summary import failure_summary
        value=self._console().status()
        value['failure_summary']=failure_summary(value)
        return value
    def demo_console_start(self,body):return self._console().start(body)
    def demo_console_stop(self):
        self.operations_stop();return self._console().status()
    def demo_console_recover(self,body):return self._console().recover(body)
    def slam_settings(self,body=None):
        from .motion.slam_policy import read_policy,write_policy
        if body is None:return read_policy(self.root)
        if self._console().active():raise RuntimeError('TASK_ACTIVE_STOP_BEFORE_CHANGING_SCENE_SETTINGS')
        value=write_policy(self.root,body)
        self.dispatcher.scene_invalidate('SLAM_POLICY_CHANGED')
        return value
    def demo_console_scene(self):
        console=self._console();console.status()
        return console.monitor.scene_payload()
    def call(self,method,args=(),kwargs=None):
        if method == 'dispatch' and args and isinstance(args[0], str):
            import shlex
            command = shlex.split(args[0])
            if command and command[0] == 'manual-pose':
                from .motion.saved_pose_controls import dispatch
                return dispatch(self, command[1:])
            if len(command) == 5 and command[:2] == ['arm', 'mirror'] and command[3] == 'from':
                destination, source = command[2], command[4]
                return self.joint_mirror(dict(source_arm=source, destination_arm=destination,
                    authorization='MIRROR %s FROM %s' % (destination.upper(), source.upper())))
            if command == ['arm', 'mirror', 'status']:
                return self.physical_status()
            if command == ['arm', 'mirror', 'stop']:
                return self.operations_stop()
        if method == 'manual_gripper':
            return self.manual_gripper(*list(args), **dict(kwargs or {}))
        if method == 'joint_mirror':
            return self.joint_mirror(*list(args), **dict(kwargs or {}))
        if method=='dispatch' and args:
            if args[0] in ('demo console status','demo console list','demo console stop'):
                return {'demo console status':self.demo_console_status,'demo console list':self.demo_console_catalog,
                        'demo console stop':self.demo_console_stop}[args[0]]()
            if args[0] in ('demo stop','motion stop') and getattr(self,'_demo_console',None) and self._demo_console.active():return self.demo_console_stop()
        if method in ('demo_console_catalog','demo_console_status','demo_console_start','demo_console_stop','demo_console_scene','demo_console_recover','slam_settings'):
            return getattr(self,method)(*list(args),**dict(kwargs or {}))
        console=getattr(self,'_demo_console',None)
        if console and console.active():
            body=args[0] if args and isinstance(args[0],dict) else {}
            critical={'manual_pose_prepare','manual_pose_execute','motion_execute','base_move','start_pick_reset_timing','roundtrip_start','roundtrip_resume',
                      'roundtrip_settings','operations_update','run_p39b'}
            if method in critical and not console.permits(body):raise RuntimeError('Demo控制台占用执行资源；先停止当前任务')
            if method=='dispatch' and args and args[0] not in ('status','help','demo list','system info'):
                raise RuntimeError('Demo运行中禁止其他ART控制指令；使用统一停止按钮')
            if method=='demo_stop':return self.demo_console_stop()
        if method == 'motion_stop': return self.operations_stop()
        if method in ('saved_pose_catalog','saved_pose_prepare','saved_pose_capture','manual_pose_prepare','manual_pose_execute','motion_execute', 'operations_stop', 'base_move', 'physical_status','start_pick_reset_timing',
                      'roundtrip_start','roundtrip_status','roundtrip_settings','roundtrip_resume','roundtrip_stop','roundtrip_command_status','task_status'):
            return getattr(self,method)(*list(args),**dict(kwargs or {}))
        allowed={
            "operations_status", "operations_update", "operations_offset_convert", "berth_select", "berth_target", "berth_detect_corner",
            "robot_telemetry", "jog_plan", "save_trajectory", "base_preview",
            "system_info","scene_status","scene_scan","scene_invalidate",
            "motion_status","motion_plan","motion_preview","motion_stop",
            "demo_list","demo_status","demo_inspect","demo_select","demo_prepare","demo_stop",
            "skill_list","skill_show","scheme_list","scheme_show","scheme_clone",
            "scheme_validate","scheme_preview","scheme_save","task_list","task_show",
            "task_prepare","task_replay","task_status","task_stop","dispatch"}
        if method not in allowed:raise ValueError("backend method not exposed: %s"%method)
        target=(self.robot_telemetry if method=='robot_telemetry' else self.scene_scan if method=='scene_scan'
                else self.system_info if method=="system_info" else getattr(self.dispatcher,method))
        return target(*list(args),**dict(kwargs or {}))


class _Handler(BaseHTTPRequestHandler):
    backend=None
    def _json(self,value,status=200):
        data=json.dumps(value,indent=2).encode();self.send_response(status)
        self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(data)))
        self.end_headers();self.wfile.write(data)
    def _body(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length","0"))) or b"{}")
    def do_GET(self):
        if self.path=="/health":self._json({"ready":True,**self.backend.system_info()})
        elif self.path=="/v1/system/info":self._json(self.backend.system_info())
        else:self._json({"error":"not found"},404)
    def do_POST(self):
        try:
            body=self._body()
            if self.path=="/v1/call":value=self.backend.call(body["method"],body.get("args",[]),body.get("kwargs"))
            elif self.path=="/v1/task/prepare":value=self.backend.call("task_prepare",[body["task_id"]])
            elif self.path=="/v1/task/run":value=self.backend.run_p39b(body)
            else:return self._json({"error":"not found"},404)
            self._json(value)
        except Exception as exc:self._json({"error":"%s: %s"%(type(exc).__name__,exc)},409)
    def log_message(self,pattern,*args):pass


class CanonicalBackendClient:
    """ART/WebUI client; no hardware or planner instance is created here."""
    def __init__(self,url=None):self.url=(url or os.environ.get("ARES_R_BACKEND_URL") or "http://127.0.0.1:8766").rstrip("/")
    def _request(self,path,payload=None):
        request=Request(self.url+path,data=(None if payload is None else json.dumps(payload).encode()),
            headers={"Content-Type":"application/json"},method="GET" if payload is None else "POST")
        try:
            with urlopen(request,timeout=300) as response:return json.loads(response.read())
        except HTTPError as exc:
            value=json.loads(exc.read() or b"{}")
            raise RuntimeError(value.get("error","backend HTTP %d"%exc.code))
    def system_info(self):return self._request("/v1/system/info")
    def __getattr__(self,name):
        return lambda *args,**kwargs:self._request("/v1/call",{"method":name,"args":args,"kwargs":kwargs})


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=8766);parser.add_argument("--config",default="config/system.json")
    args=parser.parse_args();_Handler.backend=CanonicalBackend(load_config(args.config))
    server=ThreadingHTTPServer((args.host,args.port),_Handler)
    print("ARES-R canonical backend: http://%s:%d"%(args.host,args.port),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()


if __name__=="__main__":main()
