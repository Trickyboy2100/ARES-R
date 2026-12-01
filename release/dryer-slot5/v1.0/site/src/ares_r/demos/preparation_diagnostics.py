"""Read the owned preparation artifacts instead of hiding nested stderr."""
import json
import re
from pathlib import Path


def preparation_failure(prepared):
    prepared=Path(prepared)
    def read(name):
        try:return json.loads((prepared/name).read_text())
        except (OSError,ValueError):return {}
    timings=read('timings.json')
    failed=[r for r in timings.get('stages',[]) if r.get('state')=='FAIL']
    if not failed:return None
    phase=max(failed,key=lambda r:r.get('start_s',0))['stage']
    log_name={'OBSERVATION':'capture.log','CUROBO_PREGRASP':'pregrasp/planning.log','BUILD_PICK_PACKAGE':'package.log'}.get(phase,'prepare.log')
    diagnostic=dict(phase=phase,code='PREPARATION_FAILED',
        reason=failed[-1].get('error','准备阶段失败'),
        planner_solve_started=any(r.get('stage')=='CUROBO_PREGRASP' for r in timings.get('stages',[])),
        root_log_path=str(prepared/log_name))
    try:diagnostic['stderr_tail']=(prepared/log_name).read_text()[-5000:]
    except OSError:pass
    exceptions=re.findall(r'^(?:RuntimeError|ValueError|TimeoutError|PermissionError): (.+)$',diagnostic.get('stderr_tail',''),re.M)
    if exceptions:
        actual=exceptions[-1]
        diagnostic['reason']=actual
        code=re.match(r'^([A-Z][A-Z0-9_]{3,})\b',actual)
        if code:diagnostic['code']=code.group(1)
    precheck=read('pregrasp/contact_lift_precheck.json')
    if phase=='CONTACT_GEOMETRY_IK' and precheck and not precheck.get('passed'):
        branches=precheck.get('branches',[])
        solved=[b for b in branches if b.get('complete') and b.get('samples') and all(s['passed'] for s in b['samples'])]
        rejected=[v for b in solved for v in b.get('orientation_validation',{}).values() if not v.get('passed')]
        if rejected:
            level=max(float(v['max_level_error_deg']) for v in rejected)
            tolerance=min(float(v['tolerance_deg']) for v in rejected)
            diagnostic.update(code='CONTACT_LEVEL_CONSTRAINT_FAILED',
                reason='接触段IK已解出，但水平参考检查为%.4f°，超过%.1f°；尚未进入cuRobo规划。'%(level,tolerance),
                max_level_error_deg=level,tolerance_deg=tolerance,kinematic_branches_solved=len(solved),collision_failure=False)
        else:
            diagnostic.update(code=precheck.get('failure_code','CONTACT_IK_NO_FEASIBLE_BRANCH'),
                reason='接触/初始抬升IK数值预检未通过；不等同于点云碰撞或目标绝对不可达。')
        diagnostic['precheck_path']=str(prepared/'pregrasp/contact_lift_precheck.json')
    return diagnostic


def execution_failure(prepared):
    """Decode persisted execution errors, including legacy pre-dispatch scans."""
    output=Path(prepared)/'hold-execution'
    def read(name):
        try:return json.loads((output/name).read_text())
        except (OSError,ValueError):return {}
    confirmation=read('target-confirmation.json')
    if 'position_gap_m' in confirmation and (confirmation['position_gap_m']>.003 or confirmation.get('rotation_gap_deg',0)>3):
        events=read('events.json')
        only_preflight=isinstance(events,list) and events and all(row.get('stage') in ('PREFLIGHT','GRIPPER_RUNTIME_PREFLIGHT') for row in events)
        return dict(code='TARGET_CONFIRMATION_DRIFT',phase='TARGET_CONFIRMATION',
            reason='规划已完成，执行前重复ID1识别相差%.3fmm / %.3f°（阈值3mm / 3°）。'%(confirmation['position_gap_m']*1000,confirmation.get('rotation_gap_deg',0)),
            position_gap_m=confirmation['position_gap_m'],rotation_gap_deg=confirmation.get('rotation_gap_deg'),
            manipulation_motion_dispatched=False if only_preflight else None,
            root_log_path=str(output/'target-confirmation.json'))
    failure=read('execution-failure.json')
    if failure.get('error'):
        if 'ARRIVAL_NOT_CONFIRMED' in failure['error']:
            stage=failure.get('stage','EXECUTION');sidecar=read(stage.lower()+'.arrival-check.json')
            events=[]
            try:
                for line in (output/(stage.lower()+'.jsonl')).read_text().splitlines():
                    try:events.append(json.loads(line))
                    except ValueError:pass
            except OSError:pass
            native_ok=(any(e.get('event')=='target_reached' for e in events) and
                any(e.get('event')=='servo_disabled' and e.get('code')==0 for e in events) and
                not any(e.get('event') in ('failed','abort') for e in events))
            return dict(code='ARRIVAL_NOT_CONFIRMED',phase=stage,
                reason=('Native已报告到位并关闭Servo；' if native_ok else '')+'外层状态回读未取得连续到位确认；不是扫描或cuRobo规划失败。',
                native_target_reached=native_ok,arrival_samples=sidecar,
                root_log_path=str(output/(stage.lower()+'.arrival-check.json' if sidecar else 'execution-failure.json')))
        return dict(code='EXECUTION_STAGE_FAILED',phase=failure.get('stage','EXECUTION'),
                    reason=failure['error'],root_log_path=str(output/'execution-failure.json'))
    return None
