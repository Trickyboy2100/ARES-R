"""Canonical-owned one-click demo orchestration, additive to golden runners.

No motion on import, page refresh, restart or catalog selection. Resource
preparation isolates a new run and reuses/starts only the owned RC1 planner.
"""
import copy,json,os,pty,secrets,signal,sqlite3,subprocess,sys,threading,time,uuid
from pathlib import Path
from .registry import _atomic_json

TERMINAL={'SUCCEEDED','FAULT','STOPPED','RECOVERY_REQUIRED','IDLE'}

def read(path,default=None):
    try:return json.loads(Path(path).read_text())
    except (OSError,ValueError):return default

def tail(path,limit=18000):
    try:
        with Path(path).open('rb') as f:
            f.seek(0,2);f.seek(max(0,f.tell()-limit));return f.read().decode('utf-8','replace')
    except OSError:return ''


def contact_level_env(definition):
    """`demo.json:safety.contact_level_tolerance_deg` -> 子进程环境变量。

    2026-11-13 现场要求把 demo-2-branch 的接触/抬升段水平门限从 3° 放宽到 6°
    （实测 5700 检测到的目标姿态本身前倾 4.447°，重试 5.146°，四个 IK 分支全被
    `contact_lift_precheck` 的 LEVEL_YAW_FREE 门限拒掉 -> CONTACT_IK_NO_FEASIBLE_BRANCH）。
    该阀值只进 `precheck_contact_lift`，不改变到达点、不改变任何原生执行包；因为
    demo.json 不在 pinned_inputs 里，这条开关不会动到 golden 的冻结输入。
    未声明时返回 {}（= 保持 3° 默认）。
    """
    value=(definition.get('safety') or {}).get('contact_level_tolerance_deg')
    if value is None:return {}
    return {'ARES_R_CONTACT_LEVEL_TOLERANCE_DEG':repr(float(value))}


class DemoConsole:
    def __init__(self,backend):
        self.backend=backend;self.root=Path(backend.root).resolve();self.lock=threading.RLock()
        self.path=self.root/'worklog/runtime/demo-console/job.json';self.thread=None;self.child=None
        self.cancel=threading.Event();self.token=None
        self.job=read(self.path,{'state':'IDLE'})
        if self.job.get('state') not in TERMINAL:
            self.job.update(state='RECOVERY_REQUIRED',error='后台重启；不自动恢复任务，请检查现场后停止/处理')
        self.monitor=None

    def active(self):return (self.job.get('state') not in TERMINAL or self.job.get('state')=='RECOVERY_REQUIRED'
                            or self.thread is not None and self.thread.is_alive()
                            or self.child is not None and self.child.poll() is None)

    def catalog(self):
        values=read(self.root/'demos/catalog_aliases.json',{}).get('demos',[])
        from .sift_candidate_release import catalog_entry
        values.append(catalog_entry(self.root))
        from .sift_hold_delivery import catalog_entry as sift_hold_entry
        values.append(sift_hold_entry(self.root))
        return dict(demos=values,golden_is_type=True,auto_start=False,
            cleanup_policy='仅隔离新运行目录、复用/启动本目录闲置planner；不删除证据、不终止他人GPU任务、不清controller故障')

    def permits(self,body):
        if not self.active():return True
        supplied=str((body or {}).get('demo_console_token',''))
        if self.token and supplied and secrets.compare_digest(supplied,self.token):return True
        # Legacy roundtrip already has a scoped canonical owner token.
        expected=self.backend.roundtrip._meta().get('cycle_token')
        return bool(self.job.get('strategy')=='roundtrip' and expected and
            secrets.compare_digest(str((body or {}).get('cycle_token','')),expected))

    def update(self,**values):
        with self.lock:
            self.job.update(values);_atomic_json(self.path,self.job)

    def event(self,stage,state,detail=None):
        with self.lock:
            rows=self.job.setdefault('events',[])
            rows.append(dict(stage=stage,state=state,at_unix=time.time(),detail=detail or {}))
            self.update(stage=stage,events=rows[-200:])

    def start(self,body):
        alias=body.get('alias');definition=next((v for v in self.catalog()['demos'] if v['alias']==alias),None)
        if not definition:raise ValueError('unknown demo alias')
        from .sift_hold_delivery import ALIAS as sift_hold_alias
        if alias==sift_hold_alias:
            if definition.get('execution_ready') is not True:raise ValueError('AC0F0_PROFILE_NOT_READY')
            if body.get('empty_hand_confirmed') is not True or not body.get('request_id'):raise PermissionError('AC0F0_EMPTY_HAND_AND_REQUEST_ID_REQUIRED')
        from .sift_candidate_release import ALIAS as sift_candidate_alias
        # 开发模式（前端「使用模式=开发模式」）显式声明后，允许绕过候选的现场
        # 无运动预检闸，用于调试 AC0F0-02；交付模式仍要求 site-preflight.json 通过。
        development = (body.get('mode')=='development')
        preflight_bypassed = False
        if alias==sift_candidate_alias and definition.get('execution_ready') is not True:
            if not development:
                raise ValueError('AC0F0_02_SITE_PREFLIGHT_NOT_READY')
            preflight_bypassed = True
        if body.get('authorization')!='RUN '+alias or body.get('onsite_observer_confirmed') is not True or body.get('prepared_environment_confirmed') is not True:
            raise PermissionError('须确认对应Demo准备条件及现场监督后点击启动')
        if definition['strategy']=='roundtrip' and body.get('historical_recovery_acknowledged') is not True:
            raise PermissionError('须确认历史完整取放版未完成无人干预连续验收')
        self.backend.roundtrip.check_physical_access({})
        physical=self.backend.physical_status()
        with self.lock,self.backend._physical_guard:
            self.backend.roundtrip.check_physical_access({})
            if self.active():
                if body.get('request_id') and body['request_id']==self.job.get('request_id') and alias==self.job.get('alias'):
                    return dict(self.job,duplicate_suppressed=True)
                raise RuntimeError('任务占用中；不能重复启动')
            if physical.get('state')=='RUNNING' or self.backend._base_running or self.backend._physical_process is not None:
                raise RuntimeError('已有机械臂/底盘任务运行')
            run_id=uuid.uuid4().hex;out=self.root/'worklog/evidence/demo-console'/run_id;out.mkdir(parents=True)
            self.cancel.clear();self.token=secrets.token_hex(24)
            self.job=dict(state='PREPARING',stage='ISOLATE_RUN',run_id=run_id,alias=alias,
                demo_id=definition['demo_id'],strategy=definition['strategy'],request_id=body.get('request_id'),
                output=str(out),started_at_unix=time.time(),events=[],auto_resume=False,
                preflight_bypassed=preflight_bypassed)
            self.update();_atomic_json(out/'authorization.json',dict(body,accepted_at_unix=time.time()))
            self.thread=threading.Thread(target=self._run_and_finalize,args=(definition,),daemon=True);self.thread.start()
            return copy.deepcopy(self.job)

    def check_cancelled(self):
        if self.cancel.is_set():raise RuntimeError('STOP_REQUESTED')

    def _tail_progress(self,log,offset):
        """读子脚本新输出的进度行，刷新「当前阶段」与「准备/规划累计」。

        子脚本每进一个阶段/每 5 s 心跳打印一行 JSON（`prepare_elapsed_s` /
        `planning_elapsed_s` / `total_elapsed_s`）。
        """
        try:
            with Path(log).open('rb') as stream:
                stream.seek(offset);chunk=stream.read();offset=stream.tell()
        except OSError:
            return offset
        stage=self.job.get('stage');prep=dict(self.job.get('preparation') or {})
        rows=list(prep.get('stages') or [])
        for line in chunk.decode('utf-8','replace').splitlines():
            line=line.strip()
            if not line.startswith('{') or '"progress"' not in line:continue
            try:value=json.loads(line)
            except ValueError:continue
            stage=value.get('stage') or stage
            if value.get('progress')=='END' and value.get('phase'):
                rows=[r for r in rows if r.get('stage')!=value.get('phase')]
                rows.append(dict(stage=value['phase'],wall_s=value.get('phase_elapsed_s') or 0.0,state='PASS'))
            prep=dict(elapsed_s=round(float(value.get('prepare_elapsed_s') or 0.0)+float(value.get('planning_elapsed_s') or 0.0),2),
                      prepare_elapsed_s=value.get('prepare_elapsed_s'),planning_elapsed_s=value.get('planning_elapsed_s'),
                      execute_elapsed_s=value.get('execute_elapsed_s'),stages=rows)
            self.update(stage=stage,phase=value.get('phase'),preparation=prep,
                        elapsed_s=value.get('total_elapsed_s') or 0.0)
        return offset

    def command(self,args,name,tty=False,timeout=None,env_extra=None):
        self.check_cancelled();log=Path(self.job['output'])/(name+'.log')
        master=slave=None
        if tty:master,slave=pty.openpty()
        env=dict(os.environ,PYTHONPATH=str(self.root/'src'),ARES_R_DEMO_CONSOLE_TOKEN=self.token,
                 ARES_R_ROUNDTRIP_API_URL=os.environ.get('ARES_R_ROUNDTRIP_API_URL','http://127.0.0.1:8775'))
        env.update(env_extra or {})
        try:
            with log.open('x') as stream:
                self.child=subprocess.Popen([str(v) for v in args],cwd=self.root,env=env,
                    stdin=slave if tty else subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
                if slave is not None:os.close(slave);slave=None
                self.update(log=str(log),process_pid=self.child.pid)
                deadline=time.monotonic()+float(timeout or (600 if name=='execute' else 240))
                offset=0
                while self.child.poll() is None:
                    self.check_cancelled()
                    if time.monotonic()>deadline:raise TimeoutError('阶段超时：'+name)
                    offset=self._tail_progress(log,offset)
                    time.sleep(.1)
                self._tail_progress(log,offset)
                if self.child.returncode:raise RuntimeError('阶段失败：'+str(log)+'\n'+tail(log,2500))
        finally:
            if slave is not None:os.close(slave)
            if master is not None:os.close(master)

    def resources(self):
        self.event('ISOLATE_RUN','PASS',{'new_directory':self.job['output'],'old_evidence_deleted':False,'foreign_processes_killed':False})
        from ..motion.planner_service_client import status,start,SOCKET
        expected=self.root/'worklog/runtime/rc1-webui/planner.sock'
        if SOCKET!=expected:raise RuntimeError('planner socket不是本RC1所属路径')
        state=status()
        if state.get('active_job_id'):raise RuntimeError('planner正在被其他请求使用')
        if not state.get('ok'):
            manifest=read(expected.parent/'services.json',{})
            if manifest.get('repository_root')!=str(self.root):raise RuntimeError('无法核实planner归属')
            owned=next((v for v in manifest.get('processes',[]) if v['service']=='planner'),None)
            if not owned or Path('/proc',str(owned['pid'])).exists():raise RuntimeError('planner进程仍存在或归属未知；不自动清除')
            if expected.exists():expected.rename(expected.with_name('planner-stale-console-'+str(time.time_ns())+'.sock'))
            state=start(sys.executable,self.root)
            if not state.get('ok'):raise RuntimeError('planner启动失败')
            owned['previous_pid']=owned['pid'];owned['pid']=state['pid'];_atomic_json(expected.parent/'services.json',manifest)
        self.event('RESOURCE_READY','PASS',dict(planner=state,policy='保留热缓存；仅复用/启动本任务planner，不强清共享显存'))

    def _run(self,definition):
        try:
            self.resources();self.check_cancelled();strategy=definition['strategy']
            if strategy=='pick_reset':
                import runpy
                client=runpy.run_path(str(self.root/'scripts/run_pick_reset_demo.py'))
                client['verify_pinned_inputs'](self.root)
                prepared=self.root/'worklog/evidence/demo-runs'/definition['demo_id']/('console_'+self.job['run_id'])
                prepared.parent.mkdir(parents=True,exist_ok=True);self.update(prepared=str(prepared))
                self.event('OBSERVE_PLAN_GEOMETRY','START')
                level_env=contact_level_env(definition)
                if level_env:
                    self.event('CONTACT_LEVEL_TOLERANCE','PASS',dict(level_env))
                self.command([sys.executable,'scripts/studies/20261022-pick-reset/prepare_pick_reset_bundle.py','--output-root',prepared],'prepare',env_extra=level_env)
                self.event('OBSERVE_PLAN_GEOMETRY','PASS');self.event('INITIAL_NATIVE','START')
                self.command([sys.executable,'scripts/package_pick_reset_timing.py','--prepared',prepared,'--segments','pregrasp,contact,retreat,center',
                    '--settle-tail',str(int(read(self.root/'demos/right_arm_grasp_place_roundtrip_v1/parameters.json',{}).get('native_settle_tail_samples') or 0))],'package',env_extra=level_env)
                self.event('INITIAL_NATIVE','PASS');self.check_cancelled();self.update(state='RUNNING')
                self.backend.start_pick_reset_timing(dict(prepared=str(prepared),authorization='RIGHT PICK RESET TIMING',onsite_observer_confirmed=True))
                while True:
                    self.check_cancelled();state=self.backend.physical_status();self.update(execution=state)
                    if state['state']!='RUNNING':
                        if state['state']!='SUCCEEDED' or state.get('study_state')!='COMPLETED':raise RuntimeError(str(state))
                        break
                    time.sleep(.3)
                self.update(result=read(prepared/'execution/result.json'))
            elif strategy=='return_center':
                self.event('RETURN_CENTER_EXECUTE','START');self.update(state='RUNNING')
                self.command([sys.executable,'scripts/run_return_center_demo.py','--execute',
                    '--authorization','RIGHT RETURN CENTER','--onsite-observer-confirmed'],'execute')
                proof=read(self.root/'worklog/evidence/demo-runs'/'right_arm_return_center_v1'/'last-run.json',{})
                if proof.get('result') not in ('AT_CENTER','ALREADY_AT_CENTER'):
                    raise RuntimeError('return-center proof missing: '+str(proof))
                self.update(prepared=proof.get('run_dir'),result=proof)
            elif strategy=='sift_fetch_hold_v2':
                from .sift_hold_delivery import SOURCE_SHA, VERSION
                self.event('SIFT_FETCH_HOLD_PREPARE','START')
                self.update(state='RUNNING',capability_code='AC0F0',capability_version=VERSION,parameters_sha256=SOURCE_SHA)
                self.command([sys.executable,'scripts/run_sift_fetch_hold_id10.py'],'execute',timeout=1500)
                result=self.backend.physical_status()
                out=Path(result.get('study_output',''))
                proof=read(out/'block_result.json',{})
                if (result.get('state')!='SUCCEEDED' or result.get('hold_after_lift') is not True
                        or proof.get('terminal_state')!='HELD_CONFIRMED' or proof.get('success') is not True
                        or not proof.get('payload_session_id')):
                    raise RuntimeError('AC0F0_HOLD_PROOF_MISSING')
                self.update(prepared=str(out.parent),business_output=str(out),execution=result,result=proof)
            elif strategy=='sift_pick_reset':
                self.event('SIFT_FRESH_PREPARE_AND_EXECUTE','START')
                self.update(state='RUNNING')
                script=('scripts/run_sift_pick_reset_tcp3_candidate.py'
                    if definition['alias']=='demo-3-branch-sift-graspreset-tcp3-v2'
                    else 'scripts/run_sift_pick_reset_demo.py')
                self.command([sys.executable,script,'--execute',
                    '--authorization','RIGHT SHAIWANG STAGE1 PICK RESET','--onsite-observer-confirmed'],'execute')
                result=self.backend.physical_status()
                prepared=Path(result.get('study_output','')).parent
                proof=read(prepared/'execution/result.json',{})
                if (result.get('state')!='SUCCEEDED' or result.get('task_demo_id')!='right_arm_shaiwang_pick_reset_v1'
                    or proof.get('result')!='PICK_LIFT_REPLACE_RESET_COMPLETE' or proof.get('reset_complete') is not True):
                    raise RuntimeError('sift complete pick/reset proof missing: '+str(result))
                self.update(prepared=str(prepared),execution=result,result=proof)
            elif strategy=='dmp_place':
                # demo-5 (right_arm_dmp_place_v1) 与 demo-6 (right_arm_liaopan_dmp_place_v1)
                # 共用同一个脚本/代码路径，差异只在各自的 parameters.json；
                # `--demo-id` 同时决定参数文件与证据目录，所以这里按目录里的 demo_id 传。
                demo_id=definition['demo_id']
                self.event('DMP_PLACE_EXECUTE','START');self.update(state='RUNNING')
                self.command([sys.executable,'scripts/run_dmp_place_demo.py','--demo-id',demo_id,
                    '--stage','all','--execute',
                    '--authorization','RIGHT DMP PLACE','--onsite-observer-confirmed'],'execute',timeout=2400)
                proof=read(self.root/'worklog/evidence/demo-runs'/demo_id/'last-run.json',{})
                states=proof.get('states') or {}
                if (proof.get('result')!='PLACE_CENTER_COMPLETE'
                    or states.get('place')!='PLACED_AND_RELEASED'
                    or states.get('center')!='AT_CENTER'):
                    raise RuntimeError('dmp place/center proof missing: '+str(proof))
                self.update(prepared=proof.get('run_dir'),result=proof)
            elif strategy=='first_pick':
                self.event('LEGACY_FIRST_PICK_PREPARE','START')
                self.command([sys.executable,'scripts/run_first_pick_demo.py','--prepare'],'prepare')
                prepared=read(self.root/'logs/demo_runtime.json',{}).get('prepared_run_dir')
                if not prepared:raise RuntimeError('legacy fresh package missing')
                self.update(prepared=prepared,state='RUNNING');self.event('LEGACY_FIRST_PICK_EXECUTE','START')
                self.command([sys.executable,'scripts/run_first_pick_demo.py','--execute','--run-dir',prepared,
                    '--authorization','RIGHT FIRST PICK SUPERVISED','--onsite-observer-confirmed'],'execute',tty=True)
                state=read(self.root/'logs/demo_runtime.json',{})
                if (state.get('last_run') or {}).get('result')!='PASS_HOLD_AFTER_LIFT':raise RuntimeError('legacy HOLD proof missing')
                self.update(result=state['last_run'])
            else:
                current=self.backend.roundtrip_status();self.check_cancelled();self.update(state='RUNNING')
                self.backend.roundtrip_start(dict(authorization='RIGHT GRASP PLACE ROUNDTRIP',onsite_observer_confirmed=True,
                    contract_sha256=current['contract_sha256']))
                while True:
                    self.check_cancelled();state=self.backend.roundtrip_status()
                    self.update(execution=state,prepared=state.get('run_dir'))
                    if not state.get('running'):
                        if state.get('state')!='SUCCEEDED' and (state.get('result') or {}).get('result')!='RETURNED_GRASP':raise RuntimeError(str(state.get('failure_message') or state))
                        break
                    time.sleep(.5)
                self.update(result=state.get('result'))
            self.event('COMPLETE','PASS');self.update(state='SUCCEEDED',completed_at_unix=time.time())
        except BaseException as exc:
            self.request_stop()
            if definition['strategy']=='first_pick':
                try:self.backend.dispatcher.demo_stop()
                except Exception:pass
            try:self.backend.operations_stop()
            except Exception:pass
            # A terminated legacy parent is not proof its native descendants
            # have stopped. Never release ownership on that assumption.
            uncertain=(definition['strategy']=='first_pick' and self.job.get('state')=='RUNNING')
            if self.child is not None and self.child.poll() is None:
                try:self.child.wait(timeout=10)
                except subprocess.TimeoutExpired:uncertain=True
            self.update(state='RECOVERY_REQUIRED' if uncertain else ('STOPPED' if str(exc)=='STOP_REQUESTED' else 'FAULT'),
                error=str(exc),completed_at_unix=time.time())

    def _run_and_finalize(self, definition):
        try:
            self._run(definition)
        finally:
            with self.lock:
                if self.child is None or self.child.poll() is not None:
                    self.child=None
                    self.thread=None
                    self.token=None
                    self.cancel.clear()
                    if self.job.get('state') not in TERMINAL:
                        self.update(state='RECOVERY_REQUIRED',stage='EXECUTOR_EXITED_WITHOUT_RESULT',
                                    completed_at_unix=time.time())
                    if self.job.get('state')=='RECOVERY_REQUIRED':
                        try:
                            self.recover(dict(confirmation='RESET_FAILED_DEMO'), automatic=True)
                        except Exception as error:
                            self.update(recovery_blocker=str(error))

    def request_stop(self):
        self.cancel.set()
        child=self.child
        if child is not None and child.poll() is None:
            try:os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        if self.job.get('state')=='RECOVERY_REQUIRED':
            self.update(stop_requested=True)

    def recover(self,body, *, automatic=False):
        """Release a failed task only after exclusive sender locks and healthy SDK reads."""
        import fcntl
        from contextlib import ExitStack
        from ..motion.mirror_native import snapshot
        from .console_payload import reconcile
        if body.get('confirmation')!='RESET_FAILED_DEMO':raise ValueError('RESET_CONFIRMATION_REQUIRED')
        mode=body.get('payload_state')
        payload_only=body.get('payload_only') is True
        clear_task=body.get('clear_task') is True
        if (mode is not None or payload_only) and mode not in ('HELD','EMPTY'):
            raise ValueError('EXPLICIT_PAYLOAD_STATE_REQUIRED')
        with self.lock,self.backend._physical_guard,ExitStack() as stack:
            if 'expected_run_id' in body and body['expected_run_id']!=self.job.get('run_id'):
                raise RuntimeError('TASK_CHANGED_REFRESH_STATUS')
            if self.job.get('state') not in TERMINAL or (
                    not (payload_only or clear_task) and self.job.get('state') not in ('FAULT','STOPPED','RECOVERY_REQUIRED')):
                raise RuntimeError('NO_FAILED_TASK_TO_RESET')
            if self.thread and self.thread.is_alive() or self.child and self.child.poll() is None:
                raise RuntimeError('EXECUTOR_STILL_ACTIVE_USE_STOP_FIRST')
            if self.backend._base_running or self.backend._physical_process is not None:
                raise RuntimeError('PHYSICAL_OPERATION_ACTIVE')
            self.backend.roundtrip.check_physical_access({})
            for arm in ('left','right'):
                f=stack.enter_context(open('/tmp/ares-r-'+arm+'-servo.lock','a'))
                try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise RuntimeError('NATIVE_OWNER_ACTIVE_'+arm.upper())
            states={arm:snapshot(self.root/'native/jaka_joint_mirror',arm) for arm in ('left','right')}
            proof=dict(at_unix=time.time(),previous_state=self.job.get('state'),run_id=self.job.get('run_id'),
                       controller_health_verified=True,states=states,auto_resume=False,controller_error_clear_sent=False,
                       previous_job=self.job,payload_override=mode,payload_only=payload_only)
            path=self.root/'worklog/evidence/demo-recovery'/(uuid.uuid4().hex+'.json')
            _atomic_json(path,proof)
            payload=reconcile(self.root,mode,self.job.get('run_id')) if mode else None
            if not payload_only:
                previous=self.job
                self.job=dict(state='STOPPED',stage='RESET_READY',recovery_evidence=str(path),
                              recovery_verified_at_unix=proof['at_unix'],auto_resume=False)
                if automatic:
                    self.job['last_result']={k:previous.get(k) for k in
                        ('state','stage','run_id','alias','error','failure_diagnostics','log')}
                self.update()
                self.cancel.clear();self.token=None;self.child=None;self.thread=None
            return dict(ok=True,state='PAYLOAD_UPDATED' if payload_only else 'RESET_READY',
                        message='持物登记已更新。' if payload_only else '任务占用和故障显示已清除。',
                        payload=payload,evidence=str(path),auto_resume=False)

    def status(self):
        with self.lock:value=copy.deepcopy(self.job)
        if value.get('last_result'):
            from .failure_summary import failure_summary
            value['last_failure_summary']=failure_summary(value['last_result'])
        if value.get('strategy') in ('sift_pick_reset','sift_fetch_hold_v2') and value.get('state')=='RUNNING':
            physical=self.backend.physical_status()
            if physical.get('task_demo_id')=='right_arm_shaiwang_pick_reset_v1' and physical.get('study_output'):
                value['prepared']=str(Path(physical['study_output']).parent)
                value['execution']=physical
        from .console_payload import status as payload_status
        try:
            value['payload_status']=payload_status(self.root)
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            value['payload_status']={'state':'UNAVAILABLE'}
        value['running']=self.active()
        value['executing']=value.get('state') not in TERMINAL or bool(
            self.thread is not None and self.thread.is_alive() or
            self.child is not None and self.child.poll() is None)
        value['elapsed_s']=max(0,(value.get('completed_at_unix') or time.time())-value.get('started_at_unix',time.time()))
        prepared=Path(value['prepared']) if value.get('prepared') else None
        value['preparation']=read(prepared/'timings.json') if prepared else None
        execution=prepared/'execution' if prepared else None
        value['stages']=read(execution/'timings.json',[]) if execution else []
        value['execution_state']=read(execution/'status.json') if execution else None
        if value.get('strategy')=='first_pick':value['legacy_state']=read(self.root/'logs/demo_runtime.json')
        if value.get('strategy')=='roundtrip':value['legacy_state']=value.get('execution')
        value['log_tail']=tail(value.get('log',''))
        if execution and (prepared/'timing-runner.log').exists():value['log_tail']=tail(prepared/'timing-runner.log') or value['log_tail']
        with self.lock:
            if self.monitor is None:
                from .console_monitor import ConsoleMonitor
                self.monitor=ConsoleMonitor(self);self.monitor.start()
        value['monitor']=self.monitor.snapshot()
        return value
