"""Native dryer console adapter. Motion remains in the one shared site runner."""
import json
import fcntl
import os
import re
import signal
import time
from pathlib import Path

VERSION = '1.6.2'
# Keep the delivered ROS discovery ABI; physical ROS commissioning is separate.
REVISION = 'DRYER_SHARED_SIX_SLOTS_V1'
STRATEGY = 'dryer_shared_native'
BLOCKS = json.loads(Path(__file__).with_name('blocks.json').read_text())


def read(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def definition(row):
    code = row['native_code']
    note = ('6号位V1.5两轮取放实机成功；当前lower_center下调30mm后待复验。' if row['slot'] == 6 else
            '5号位取放有成功记录；当前共用版本及lower_center下调后待复验。' if row['slot'] == 5 else
            '左列特化IK细分无运动回放通过；后续控制器异常待实机复验。' if row['slot'] in (1, 4) else
            '上层共用路径已实现，当前泊位完整实机验收待完成。')
    return dict(alias=f'function-{code}-v{VERSION}', demo_id=code, strategy=STRATEGY,
        title=f"{row['title']} · V{VERSION}", capability_code=code, capability_version=VERSION,
        profile_revision=REVISION, ros_code=row['ros_code'], slot=row['slot'], station=row['station'],
        category=row['action'], object='料盘', tags=['Native', 'Candidate', 'Fetch' if row['action']=='F' else 'Place'],
        execution_ready=True, physical_start_enabled=True, delivery_native_ready=True,
        delivery_ros_ready=False, delivered=False, verification_note=note,
        preparation=('底盘固定、ID3可见，现场持续监督且急停可用。' +
                     ('右臂空手，指定泊位有料盘。' if row['action']=='F' else '右臂持料盘，指定泊位为空。') +
                     '使用当前TCP3及right/lower_center；MoveL100mm/s，抬升/让位70mm。'),
        blocked_code='ROS_PHYSICAL_COMMISSIONING_PENDING',
        versions=[dict(version=VERSION, alias=f'function-{code}-v{VERSION}', status='NATIVE_AVAILABLE_PENDING_SLOT_ACCEPTANCE')])


def diagnostic(message, phase, log):
    code = 'DRYER_EXECUTION_FAILED'
    match = re.search(r'errcode=(-?\d+)', message)
    if match:
        code = 'JAKA_' + match.group(1)
        reason = '控制器返回错误码 ' + match.group(1) + '；保留实际失败阶段，具体报警含义以控制器信息为准。'
    else:
        reasons = {
            'undefined symbol': ('SDK_LIBRARY_MISMATCH', 'Native二进制与实际加载的SDK动态库不匹配。'),
            'SPECIALIZED_IK_DISCONTINUITY': ('SPECIALIZED_IK_DISCONTINUITY', '左列特化轨迹逆解连续性检查失败。'),
            'WITHDRAW_ARRIVAL_TIMEOUT': ('WITHDRAW_ARRIVAL_TIMEOUT', '抬升/后撤终点回读未在期限内确认；未自动进入下一动作。'),
            'Right arm has not settled': ('ARM_NOT_SETTLED', '连续实际关节/到位状态未满足静止条件。'),
            '3020': ('EPIC_3020', 'ID3未检测出结果；核对视野和模板。'),
            '3015': ('EPIC_3015', '相机采集返回3015；查看本轮Epic原始响应。'),
            '3017': ('EPIC_3017', 'Epic切换ATOM参数失败。'),
            'Grasp readback inconclusive': ('GRASP_READBACK_INCONCLUSIVE', '闭爪回读未确认，保持当前状态，未自动继续抬升。'),
            'TRACKING': ('TRACKING_ERROR', '执行跟踪误差检查失败；查看实际关节与指令轨迹。'),
            'STOP': ('STOP_REQUESTED', '停止请求已发出；未自动续跑。'),
            'KeyboardInterrupt': ('STOP_REQUESTED', '操作员中止任务；未自动续跑。'),
            'Connection refused': ('CONNECTION_REFUSED', '依赖服务拒绝连接；查看原始日志中的目标地址。'),
        }
        code, reason = next((v for k,v in reasons.items() if k in message), (code, message[-900:]))
    return dict(code=code, phase=phase, reason=reason, root_log_path=str(log))



def sequence_detail(root, business, code):
    """Read only this job's plan-linked evidence; never infer completion from exit code."""
    plans = sorted(business.glob('*-sequence-plan.json'), key=lambda p:p.stat().st_mtime)
    if not plans:return None
    plan = read(plans[-1], {})
    pid = plan.get('plan_id','')
    if not re.fullmatch('[0-9a-f]{32}',pid):return None
    execution = root/'worklog/evidence/manual-pose'/pid/'execute'
    candidates = sorted(execution.glob('segment-*-*'), key=lambda p:p.stat().st_mtime)
    if not candidates:return None
    current = candidates[-1]
    number = int(current.name.split('-')[1])
    place = 'P' in code
    has_clearance = code[-1] in '1234'
    names = (['PREPLACE_CLEARANCE','ABOVE_SLOT','DESCEND_PLACE','RETREAT','LOWER_CENTER'] if has_clearance else
             ['ABOVE_SLOT','DESCEND_PLACE','RETREAT','LOWER_CENTER']) if place else ['PREGRASP','ADVANCE_GRASP']
    stage = names[number-1] if 0<number<=len(names) else 'SEGMENT_'+str(number)
    native = execution/('segment-'+str(number)+'-execute')/'movel-native.jsonl'
    rows=[]
    if native.exists():
        for line in native.read_text(errors='replace').splitlines():
            try:rows.append(json.loads(line))
            except ValueError:pass
    return dict(stage=stage, plan_id=pid, segment=number, root_log_path=str(native if native.exists() else current/'prepared.json'),
                segment_motion_dispatched=any(r.get('event')=='dispatch' for r in rows),
                segment_arrival_confirmed=(execution/('segment-'+str(number)+'-execute')/'result.json').exists())


def native_lock_busy():
    path=Path('/tmp/ares-r-right-servo.lock')
    if not path.exists():return False
    with path.open('r') as stream:
        try:fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return True
        fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
    return False


def install(base):
    class DryerCatalog(base):
        def catalog(self):
            value = super().catalog()
            value['demos'] = [*value['demos'], *(definition(row) for row in BLOCKS)]
            return value

        def start(self, body):
            # Old blocked ROS/native aliases remain blocked, never silently retargeted.
            if any(body.get('alias') == f"function-{r['native_code']}-v1.0" for r in BLOCKS):
                raise RuntimeError('PRESERVED_V1_0_NOT_STARTABLE_USE_CURRENT_NATIVE_ENTRY')
            return super().start(body)

        def _tail_progress(self, log, offset):
            if self.job.get('strategy') != STRATEGY:
                return super()._tail_progress(log, offset)
            with Path(log).open('rb') as stream:
                stream.seek(offset)
                while True:
                    pos = stream.tell()
                    line = stream.readline()
                    if not line or not line.endswith(b'\n'):
                        return pos
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if row.get('progress') == 'START':
                        self.update(stage=row['stage'])
                        self.event(row['stage'], 'START')
                    elif row.get('progress') == 'END':
                        self.event(row['stage'], row.get('state', 'PASS'), row)

        def _run(self, spec):
            if spec.get('strategy') != STRATEGY:
                return super()._run(spec)
            out = Path(self.job['output'])
            business = out / 'business'
            log = out / 'dryer.log'
            self.update(state='RUNNING', capability_version=VERSION, stage='START', business_output=str(business))
            (out/'definition.json').write_text(json.dumps(spec, ensure_ascii=False, indent=2))
            try:
                self.command([self.root/'.venv/bin/python', '-u',
                    self.root/'experiments/dryer-slot-probe-20261201/dryer_slot.py',
                    '--action', spec['category'], '--slot', str(spec['slot']), '--execute'],
                    'dryer', timeout=900, env_extra={'ARES_DRYER_RUN_OUTPUT': str(business), 'PYTHONUNBUFFERED':'1'})
                result = read(business/'result.json', {})
                expected = 'HOLD_LOWER_CENTER' if spec['category']=='F' else 'COMPLETED'
                if result.get('state') != expected or result.get('function') != spec['capability_code']:
                    raise RuntimeError('DRYER_TERMINAL_RESULT_MISSING_OR_MISMATCH: '+str(result))
                self.update(state='SUCCEEDED', stage=expected, result=result, completed_at_unix=time.time())
                self.event(expected, 'PASS', dict(result_path=str(business/'result.json')))
            except Exception as exc:
                # Stop only this task's process group; preserve payload and controller faults.
                self.request_stop()
                stop_error = None
                try:
                    self.backend.operations_stop()
                except Exception as error:
                    stop_error = str(error)
                uncertain = False
                if self.child is not None:
                    try:
                        self.child.wait(timeout=12)
                    except Exception:
                        uncertain = True
                try:
                    uncertain = uncertain or self.backend.physical_status().get('state') == 'RUNNING' or native_lock_busy()
                except Exception:
                    uncertain = True
                result = read(business/'result.json', {})
                raw = log.read_text(errors='replace')[-14000:] if log.exists() else ''
                message = str(exc)+'\n'+str(result.get('error',''))+'\n'+raw
                phase = result.get('stage') or self.job.get('stage', 'UNKNOWN')
                if result.get('events') and result['events'][-1].get('state') in ('START','FAILED'):
                    phase = result['events'][-1].get('stage', phase)
                stopped = str(exc) == 'STOP_REQUESTED'
                details = sequence_detail(self.root,business,spec['capability_code'])
                diag = diagnostic(message,phase,log)
                if details and phase in ('OPEN_PREGRASP_ADVANCE_CLOSE','PLACE_RELEASE_RETREAT_LOWER_CENTER','EXECUTE_PREPARED','MOVEL_SEQUENCE'):
                    phase = details['stage']
                    diag.update(phase=phase,root_log_path=details['root_log_path'])
                self.update(state='RECOVERY_REQUIRED' if uncertain else ('STOPPED' if stopped else 'FAULT'),
                    stage=phase, result=result, error=message, stop_error=stop_error,
                    failure_diagnostics=diag, completed_at_unix=time.time())

        def _run_and_finalize(self, spec):
            if spec.get('strategy') != STRATEGY:
                return super()._run_and_finalize(spec)
            # Never auto-clear an uncertain hardware stop.
            try:
                self._run(spec)
            finally:
                with self.lock:
                    if self.child is None or self.child.poll() is not None:
                        self.child=None; self.thread=None; self.token=None; self.cancel.clear()
                    if self.job.get('state') == 'RUNNING':
                        self.update(state='RECOVERY_REQUIRED', error='DRYER_EXECUTOR_EXITED_WITHOUT_RESULT')

        def status(self):
            value = super().status()
            if value.get('strategy') != STRATEGY:
                return value
            out = Path(value['output'])/'business'
            timings = []
            try:
                for line in (out/'stage-timings.jsonl').read_text().splitlines():
                    try: timings.append(json.loads(line))
                    except ValueError: pass
            except OSError: pass
            value['stages'] = timings
            detail = sequence_detail(self.root,out,value.get('demo_id',''))
            if detail:
                value['motion_detail'] = detail
                if value.get('stage') in ('MOVEL_SEQUENCE','EXECUTE_PREPARED'):
                    value['stage'] = detail['stage']
            value['preparation'] = dict(elapsed_s=sum(r['elapsed_s'] for r in timings if r['stage']=='SCAN_ID3'), stages=timings)
            value['result'] = read(out/'result.json', value.get('result'))
            from ares_r.demos.failure_summary import failure_summary
            value['failure_summary'] = failure_summary(value)
            return value
    return DryerCatalog
