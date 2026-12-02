"""AA0F0 native Console capability using the existing pinned business adapter."""
import hashlib
import json
from pathlib import Path
import sys
import time

ALIAS = 'function-AA0F0'
BLOCK = 'pick.scale.tray.v1'
DEBUG_ALIAS = 'function-AA0F0-contact-debug'
BIAS_ALIAS = 'function-AA0F0-B'


def load(path):
    return json.loads(Path(path).read_text())


def verify_profile(root, library):
    profile = next(row for row in load(library / 'block_registry.json')['blocks'] if row['block_id'] == BLOCK)
    source = root / 'demos/right_arm_pick_lift_replace_reset_v1/source_parameters.json'
    actual = root / 'demos/right_arm_grasp_place_roundtrip_v1/parameters.json'
    for path in (source, actual):
        if hashlib.sha256(path.read_bytes()).hexdigest() != profile['profile_sha256']:
            raise ValueError('AA0F0_PROFILE_CHANGED:' + str(path))
    patch = load(library / 'patches/tray_hold_manifest.json')
    if hashlib.sha256((root / 'scripts/run_pick_reset_timing.py').read_bytes()).hexdigest() != patch['source_sha256']:
        raise ValueError('AA0F0_RUNNER_REVISION_CHANGED')
    return profile


def install(base):
    class TrayFetchConsole(base):
        def library(self):
            return self.root.parent / 'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks'

        def catalog(self):
            value = super().catalog()
            value['demos'].append(dict(alias=ALIAS, demo_id=BLOCK, strategy='tray_fetch_hold',
                title='AA0F0 · 料盘天平抓取 → 抬升230mm → HOLD', tags=['Fetch', 'Golden'],
                execution_ready=True, delivered=False,
                preparation='料盘在A0天平夹具中，5700 ID1可检测；右臂空手，底盘与左臂静止，抓取和上抬230mm空间可用，现场监督与急停可用。成功后保持夹持。',
                verification_note='当前参数原生230mm抓取持稳已实机通过；ROS完整调用尚未验收。',
                start_parameters=dict(empty_hand_confirmed=True)))
            value['demos'].append(dict(alias=DEBUG_ALIAS, demo_id='AA0F0_CONTACT_DEBUG_V1',
                strategy='tray_contact_debug', title='AA0F0 · 调试至前伸完成，闭爪前停止',
                tags=['Fetch','Debug'], execution_ready=True, delivered=False,
                preparation='右臂空手、料盘在ID1夹具内、5700已开启；仅到达抓取点，保持40%开度，不闭爪不抬升。',
                verification_note='独立断点调试入口；完成后手动调整，不自动继续。',
                start_parameters=dict(empty_hand_confirmed=True)))
            value['demos'].append(dict(alias=BIAS_ALIAS, demo_id='right_arm_tray_fetch_hold_biased_v1',
                strategy='tray_fetch_biased', title='AA0F0-B · 偏置抓取 → 抬升230mm → HOLD',
                tags=['Fetch','Biased','Development'], execution_ready=True, delivered=False,
                preparation='料盘在ID1夹具内，右臂空手，5700持续运行；仅此任务使用人工校准偏置。',
                verification_note='独立偏置版，原Golden不变；完整实机待验证。',start_parameters=dict(empty_hand_confirmed=True)))
            return value

        def start(self, body):
            if body.get('alias') in (ALIAS, DEBUG_ALIAS, BIAS_ALIAS):
                if not body.get('request_id') or body.get('empty_hand_confirmed') is not True:
                    raise ValueError('AA0F0_REQUEST_AND_EMPTY_HAND_CONFIRMATION_REQUIRED')
                verify_profile(self.root, self.library())
                # Preserve the canonical duplicate-request/owner handling. A
                # new request must fail before scan/IK/planning if not ready.
                with self.lock:
                    if not self.active():
                        if body.get('alias') == BIAS_ALIAS:
                            from biased import check_high_start
                            check_high_start(self.root, self.backend.robot_telemetry())
                        from ares_r.demos.startup_preflight import check_pick_start
                        check_pick_start(self.root)
            return super().start(body)

        def _tail_progress(self, log, offset):
            offset = super()._tail_progress(log, offset)
            if self.job.get('strategy') in ('tray_fetch_hold', 'tray_contact_debug', 'tray_fetch_biased') and self.job.get('business_output'):
                path = Path(self.job['business_output']) / 'status.json'
                if path.exists():
                    try:
                        state = load(path)
                    except (OSError, ValueError):
                        return offset  # A partial monitor write is not an execution fault.
                    self.update(stage=state.get('stage', self.job.get('stage')),
                                elapsed_s=state.get('elapsed_s', 0))
            return offset

        def _run(self, definition):
            if definition['strategy'] not in ('tray_fetch_hold', 'tray_contact_debug', 'tray_fetch_biased'):
                return super()._run(definition)
            from ares_r.demos.registry import _atomic_json
            output = Path(self.job['output'])
            execution_started = False
            try:
                profile = verify_profile(self.root, self.library())
                body = load(output / 'authorization.json')
                from ares_r.demos.startup_preflight import check_pick_start
                admission = check_pick_start(self.root)
                _atomic_json(output / 'startup-preflight.json', admission)
                self.event('PICK_START_PREFLIGHT', 'PASS', admission)
                _atomic_json(output / 'approval.json', dict(operator_authorized=True,
                    supervised_commissioning_request_id=body['request_id'],
                    profile_revision=profile['profile_revision'], profile_sha256=profile['profile_sha256'],
                    canonical_adapter_revision='BUSINESS_BLOCK_ADAPTER_V1',
                    scope='AA0F0_NATIVE_FIRST_SUPERVISED_TEST'))
                self.resources()
                self.check_cancelled()
                prepared = self.root / 'worklog/evidence/demo-runs/right_arm_tray_fetch_hold_v1' / self.job['run_id']
                prepared.parent.mkdir(parents=True, exist_ok=True)
                self.update(prepared=str(prepared), stage='FRESH_OBSERVE_AND_PLAN')
                preparation = [sys.executable, 'scripts/studies/20261022-pick-reset/prepare_pick_reset_bundle.py', '--output-root', str(prepared)]
                biased = definition['strategy'] == 'tray_fetch_biased'
                if biased:
                    from biased import verify
                    verify(self.root)
                    preparation[1] = str(self.root/'release/function-AA0F0/prepare_biased.py')
                    preparation += ['--demo-id','right_arm_tray_fetch_hold_biased_v1','--parameters',str(self.root/'demos/right_arm_tray_fetch_hold_biased_v1/parameters.json')]
                self.command(preparation, 'prepare', timeout=900)
                self.check_cancelled()
                self.update(stage='NATIVE_PACKAGING')
                self.command([sys.executable, 'scripts/package_pick_reset_timing.py', '--prepared', str(prepared),
                              '--segments', 'pregrasp,contact,lift230,lower230,retreat,center' if biased else 'pregrasp,contact,retreat,center'], 'package', timeout=180)
                if biased:
                    self.command([sys.executable,str(self.root/'release/function-AA0F0/biased.py'),'bind','--site',str(self.root),'--prepared',str(prepared)],'bind-bias',timeout=60)
                self.check_cancelled()
                approval = dict(profile_sha256=profile['profile_sha256'],
                    canonical_adapter_revision='BUSINESS_BLOCK_ADAPTER_V1', operator_authorized=True,
                    supervised_commissioning_request_id=body['request_id'])
                _atomic_json(output / 'approval.json', approval)
                block_output = prepared / 'hold-execution'
                self.update(state='RUNNING', stage='EXECUTING_AA0F0', business_output=str(block_output))
                # From this point a child may have dispatched motion; keep the
                # existing stop/recovery behavior for every uncertain failure.
                execution_started = True
                if definition['strategy'] == 'tray_contact_debug':
                    self.command([sys.executable, str(self.root/'release/function-AA0F0/contact_debug.py'),
                        '--site', str(self.root), '--prepared', str(prepared), '--output', str(block_output)],
                        'execute', timeout=2400)
                    result = load(block_output/'result.json')
                    if result.get('result') != 'CONTACT_DEBUG_STOPPED_BEFORE_CLOSE':
                        raise RuntimeError('CONTACT_DEBUG_CHECKPOINT_MISSING')
                    self.update(state='SUCCEEDED', stage='AWAITING_MANUAL_ALIGNMENT', result=result,
                                completed_at_unix=time.time())
                    return
                if biased:
                    self.command([sys.executable,str(self.root/'release/function-AA0F0/biased.py'),'execute','--site',str(self.root),'--prepared',str(prepared)],'execute',timeout=2400)
                else:
                    self.command([sys.executable, str(self.library() / 'run_canonical_block.py'),
                    '--site', str(self.root), '--block', BLOCK, '--approval', str(output / 'approval.json'),
                    '--request-id', body['request_id'], '--prepared', str(prepared), '--output', str(block_output)],
                    'execute', timeout=2400)
                result = load(block_output / 'block_result.json')
                if result.get('success') is not True or result.get('terminal_state') != 'HELD_CONFIRMED':
                    raise RuntimeError('AA0F0_HOLD_RESULT_NOT_VERIFIED')
                self.update(state='SUCCEEDED', stage='HELD_CONFIRMED', result=result,
                            completed_at_unix=time.time())
            except BaseException as error:
                if execution_started:
                    self.request_stop()
                    try:
                        self.backend.operations_stop()
                    except Exception:
                        pass
                else:
                    # Kill only a still-live owned preparation child, never
                    # send robot abort for a read-only camera/planning error.
                    child = getattr(self, 'child', None)
                    if child is not None and child.poll() is None:
                        self.request_stop()
                self.update(state='RECOVERY_REQUIRED' if execution_started else 'FAULT',
                            stage='AA0F0_INTERRUPTED' if execution_started else 'PREPARATION_FAILED_NO_MOTION',
                            motion_dispatched=None if execution_started else False, error=str(error),
                            completed_at_unix=time.time())
    return TrayFetchConsole
