"""V3.0 scale procedures using the existing dryer motion primitives."""

from contextlib import contextmanager, ExitStack
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import time


PLACE_HEIGHTS_MM = {'A0': 60, 'C0': 100}
LOWER = 'right/lower_center'
CENTER = 'right/center'
ADJACENT_READ_MAX_S = 0.25
SAMPLE_TIMES = (1.2, 2.0, 3.0)
FRESH_TARGET_REVISIONS = ('A0F0_LOWER_CENTER_V3.2', 'A0P0_LOWER_CENTER_V3.2', 'C0F0_LOWER_CENTER_V3.2', 'C0P0_LOWER_CENTER_V3.2')


def emit(stage, state, payload_state='UNKNOWN', **details):
    progress = 'START' if state == 'START' else 'END'
    print(json.dumps(dict(progress=progress, stage=stage, state=state,
                          payload_state=payload_state, **details)), flush=True)


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def validate_transform(value):
    import numpy as np
    target = np.asarray(value, dtype=float)
    if (target.shape != (4, 4) or not np.isfinite(target).all()
            or not np.allclose(target[3], [0, 0, 0, 1])
            or not np.allclose(target[:3, :3].T @ target[:3, :3], np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(target[:3, :3]), 1, atol=1e-6)):
        raise ValueError('SCALE_INVALID_BODY_TARGET')
    return target.copy()


def fetch_route(grasp):
    """Slot 1's lift-before-withdraw order, with the straight scale discharge."""
    import numpy as np
    grasp = validate_transform(grasp)
    front = grasp[:3, 2]
    back = np.array([-front[0], -front[1], 0.])
    length = float(np.linalg.norm(back))
    if length < .9:
        raise ValueError('SCALE_FETCH_APPROACH_NOT_HORIZONTAL')
    pre = grasp.copy()
    pre[:3, 3] -= .055 * front
    return pre, grasp, back / length


def place_route(target, station):
    """Use equal XY and rotation for the overhead waypoint and descent."""
    target = validate_transform(target)
    above, retreat = target.copy(), target.copy()
    above[2, 3] += PLACE_HEIGHTS_MM[station] / 1000
    retreat[0, 3] -= .040
    return above, target, retreat


def profile_for(site, row):
    """Resolve the selected station profile and its native dependencies before dispatch."""

    if row['ros_code'] in ('RA0F0', 'RA0P0'):
        test_path = Path(__file__).resolve().parents[1] / 'config' / (row['ros_code'].lower() + '-supervised.json')
        config = json.loads(test_path.read_text())
        if not config.get('test_reference'):
            raise ValueError(f'SCALE_PROFILE_SOURCE_REQUIRED: {test_path}:test_reference')
    else:
        path = Path(site) / 'config/scale_lower_center_v3.site.json'
        if not path.is_file():
            raise RuntimeError(f"SCALE_V3_SITE_PROFILE_REQUIRED: {path}:blocks.{row['ros_code']}")
        config = json.loads(path.read_text()).get('blocks', {}).get(row['ros_code'], {})
    if config.get('revision') != row['revision']:
        raise RuntimeError(f"SCALE_PROFILE_REVISION_MISMATCH: {row['ros_code']}.revision expected={row['revision']}")
    historical_workspace = row['revision'] not in FRESH_TARGET_REVISIONS
    bounds = ('target_min_body_m', 'target_max_body_m') if historical_workspace else ()
    numeric_fields = [('task_translation_body_mm', 3), ('task_rotation_body_deg', 3)]
    numeric_fields.extend((bound, 3) for bound in bounds)
    for key in ('lower_center_revision', 'center_revision', *(key for key, _ in numeric_fields)):
        if key not in config:
            raise ValueError('SCALE_V3_PROFILE_FIELD_REQUIRED: ' + key)
    for key, size in numeric_fields:
        value = config[key]
        if not isinstance(value, list) or len(value) != size or not all(
                type(item) in (float, int) and math.isfinite(item) for item in value):
            raise ValueError('SCALE_V3_INVALID_PROFILE_FIELD: ' + key)
    if historical_workspace and not all(
            lo < hi for lo, hi in zip(config['target_min_body_m'], config['target_max_body_m'])):
        raise ValueError('SCALE_V3_INVALID_TARGET_WORKSPACE')
    if row['action'] == 'F':
        lift = config.get('lift_clearance_mm')
        if not isinstance(lift, (float, int)) or not 20 <= lift <= 230:
            raise ValueError('SCALE_V3_FETCH_CLEARANCE_REQUIRED')
    else:
        yaw = config.get('placement_yaw_deg')
        mode = config.get('placement_yaw_mode')
        if (mode not in ('FIXED_BODY_YAW', 'HOLD_SCAN_YAW')
                or (mode == 'FIXED_BODY_YAW' and
                    (type(yaw) not in (float, int) or not math.isfinite(yaw) or abs(yaw) > 180))):
            raise ValueError('SCALE_V3_PLACEMENT_YAW_REQUIRED')
    if row['action'] == 'F':
        binary = Path(__file__).resolve().parents[1] / 'native/withdraw_flow_v32'
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise RuntimeError(f'SCALE_WITHDRAW_EXECUTABLE_MISSING: {binary}')
        if b'SITE_TCP_V2' not in binary.read_bytes():
            raise RuntimeError(f'SCALE_WITHDRAW_PROTOCOL_MISMATCH: {binary} expected SITE_TCP_V2')
    return config


def run_workflow(row, out, runtime):
    """The same stage machine drives the native adapter and controller-free replay."""
    out.mkdir(parents=True, exist_ok=True)
    result = dict(function=row['native_code'], revision=row['revision'], events=[],
                  payload_state='UNKNOWN')
    current_stage = 'CHECK_LOWER_CENTER'
    code = row.get('ros_code',row['native_code'])
    scan_first = code == 'RA0P0'
    result['runner_build'] = code + '-3.3.3'
    transit_speed = 100
    if getattr(runtime, 'fast', False):
        transit_speed = runtime.transit.linear_speed_mm_s
        result['transit_profile'] = vars(runtime.transit)
    print('RUNNER_BUILD ' + result['runner_build'], flush=True)

    @contextmanager
    def stage(name):
        nonlocal current_stage
        current_stage = name
        started = time.monotonic()
        emit(name, 'START', result['payload_state'])
        try:
            yield
        except Exception:
            emit(name, 'FAILED', result['payload_state'], phase_elapsed_s=time.monotonic()-started)
            raise
        elapsed = time.monotonic()-started
        result['events'].append(dict(stage=name, state='PASS', elapsed_s=elapsed))
        emit(name, 'PASS', result['payload_state'], phase_elapsed_s=elapsed)

    def mark(name, payload):
        result['payload_state'] = payload
        result['events'].append(dict(stage=name, state='CONFIRMED', payload_state=payload))
        emit(name, 'CONFIRMED', payload)

    try:
        align = False
        with stage('CHECK_LOWER_CENTER'):
            if getattr(runtime, 'fast', False):
                scan_start, align = runtime.entry_pose()
            else:
                scan_start = runtime.check_at(LOWER)
            observed_at = time.monotonic()
        if row['action'] == 'F' and row['revision'] in FRESH_TARGET_REVISIONS:
            with stage('CHECK_GRIPPER_COMMUNICATION'):
                runtime.check_gripper_communication()
        if row['action'] == 'P':
            with stage('VERIFY_INCOMING_GRIP'):
                runtime.verify_grasp('place-entry')
        if align:
            with stage('ALIGN_LOWER_CENTER'):
                scan_start = runtime.move_saved(LOWER, speed=40, entry=True)
                observed_at = time.monotonic()
        if row['action'] == 'P' and not scan_first:
            with stage('LIFT_TO_CENTER'):
                scan_start = runtime.move_saved(CENTER, speed=transit_speed)
                observed_at = time.monotonic()
            mark('CENTER_CONFIRMED', 'UNKNOWN')
        with stage('SCAN_ID' + str(row['epic_id'])):
            age = time.monotonic() - observed_at
            if scan_start is not None and 0 <= age <= ADJACENT_READ_MAX_S:
                target = runtime.detect(verified_pose=scan_start)
            else:
                target = runtime.detect()
            if scan_first:
                above, placement, retreat = place_route(target, row['station'])
        if row['action'] == 'F':
            with stage('OPEN_PREGRASP_ADVANCE_CLOSE'):
                pre, grasp, back = fetch_route(target)
                runtime.grasp(pre, grasp)
            with stage('VERIFY_GRASP'):
                runtime.verify_grasp('pre-withdraw')
            mark('GRASP_CONFIRMED', 'HELD_CONFIRMED')
            with stage('LIFT_WITHDRAW_AND_LOWER_CENTER'):
                runtime.lift_withdraw_return(grasp, back)
            mark('LIFT_WITHDRAW_CONFIRMED', 'HELD_CONFIRMED')
            with stage('VERIFY_LOWER_CENTER_HOLD'):
                runtime.check_at(LOWER)
                runtime.verify_grasp('lower-center')
        else:
            if scan_first:
                with ExitStack() as active:
                    active.enter_context(stage('LIFT_TO_CENTER'))
                    def center_arrived():
                        active.close()
                        mark('CENTER_CONFIRMED','UNKNOWN')
                        active.enter_context(stage('PREPLACE_ABOVE_TARGET'))
                    runtime.lift_and_preplace(above, transit_speed, center_arrived)
            else:
                above, placement, retreat = place_route(target, row['station'])
                with stage('PREPLACE_ABOVE_TARGET'):
                    runtime.move(above, 'preplace', speed=transit_speed)
            mark('PREPLACE_CONFIRMED', 'UNKNOWN')
            with stage('DESCEND_BODY_Z'):
                runtime.move(placement, 'descend', speed=30)
            mark('DESCENT_CONFIRMED', 'UNKNOWN')
            with stage('RELEASE'):
                runtime.release()
            mark('GRIPPER_RELEASE_CONFIRMED', 'RELEASED_CONFIRMED')
            with ExitStack() as active:
                active.enter_context(stage('RETREAT'))
                def retreat_arrived():
                    active.close()
                    mark('RETREAT_CONFIRMED','RELEASED_CONFIRMED')
                    active.enter_context(stage('RETURN_LOWER_CENTER'))
                runtime.retreat_and_return(retreat,retreat_arrived)
        mark('LOWER_CENTER_CONFIRMED', result['payload_state'])
        result.update(state=row['terminal_state'], success=True, terminal_pose=LOWER)
    except Exception as error:
        result.update(state='FAILED', success=False, stage=current_stage, error=str(error))
        raise
    finally:
        save(out/'result.json', result)


class DryerRuntime:
    """Bind the V3 route to the canonical slot owner and current saved poses."""

    def __init__(self, source, row, config, out):
        import numpy as np
        self.source, self.row, self.config, self.out = source, row, config, out
        self.root = source.ROOT
        self.fast = row['ros_code'] in ('RA0F0', 'RA0P0')
        if self.fast:
            from ares_r.motion.a0_transit import PROFILE
            self.transit = PROFILE.validate()
            save(out/'transit-profile.json', dict(vars(PROFILE), block=row['ros_code']))
            if row['action']=='F':
                from ares_r.motion.block_speed import native_binary
                program = native_binary(self.root,'withdraw_a_speed_v2')
                if not os.access(program, os.X_OK) or b'A0_TRANSIT_V3.3' not in program.read_bytes():
                    raise RuntimeError('A0_TRANSIT_BINARY_MISSING')
        self._lower_arrived_at = None
        self._capture = None
        self._preplace = None
        mount = source.load('config/robot_world.json')['arms']['right']
        self.base = source.transform_xyz_rpy(mount['base_xyz_m'], mount['base_rpy_rad'])
        from ares_r.motion.saved_pose_controls import catalog
        from ares_r.motion.tcp_profile import load_site_tcp
        from tcp_transition import reset_target

        profile = load_site_tcp(self.root)
        self.tool = profile.right
        poses = catalog(self.root)['poses']
        self.poses = {}
        for name, key in ((LOWER, 'lower_center_revision'), (CENTER, 'center_revision')):
            saved, target = reset_target(self.root, name, profile=profile, poses=poses)
            pose = dict(saved, target_body_m_rad=target, tool_id=self.tool.slot)
            if not pose.get('available') or str(pose['revision']) != str(config[key]):
                raise RuntimeError('SCALE_SAVED_POSE_CHANGED: ' + name)
            self.poses[name] = pose
        lower, center = (self.poses[name]['target_body_m_rad'] for name in (LOWER, CENTER))
        if center[2] <= lower[2]:
            raise RuntimeError('SCALE_CENTER_NOT_ABOVE_LOWER_CENTER')
        save(out/'saved-poses.json', dict(poses=self.poses, center_from_lower_body_mm=(
            (np.asarray(center[:3])-lower[:3])*1000).tolist()))

    def entry_pose(self):
        from ares_r.motion.a0_transit import check_entry
        actual = self.actual()
        p = self.poses[LOWER]['target_body_m_rad']
        expected = self.source.transform_xyz_rpy(p[:3], p[3:])
        delta = check_entry(expected, actual)
        save(self.out/'entry-check.json', delta)
        return actual, delta['align']

    def check_at(self, name, actual=None):
        import numpy as np
        from scipy.spatial.transform import Rotation
        actual = self.actual() if actual is None else actual
        pose = self.poses[name]['target_body_m_rad']
        target = self.source.transform_xyz_rpy(pose[:3], pose[3:])
        translation = float(np.linalg.norm(actual[:3, 3]-target[:3, 3]))
        rotation = math.degrees(Rotation.from_matrix(target[:3, :3].T@actual[:3, :3]).magnitude())
        if translation > .003 or rotation > .5:
            raise RuntimeError(f'SCALE_SAVED_POSE_ARRIVAL_UNVERIFIED: {name} {translation*1000:.2f}mm {rotation:.2f}deg')
        return actual

    def actual(self):
        import numpy as np
        state = self.source.wait_stable()
        self._capture = state.get('captured_at_unix')
        self._preplace = None
        if state.get('controller_health_passed') is not True or state.get('in_position') is not True:
            raise RuntimeError('SCALE_TOOL_OR_CONTROLLER_STATE_CHANGED')
        self.tool.require(state)
        tcp = state['tcp_mm_rad']
        return validate_transform(self.base@self.source.transform_xyz_rpy(np.asarray(tcp[:3])*.001, tcp[3:]))

    def transit_plan(self, stage, pose, binding=None):
        import numpy as np
        from tcp_transition import require_prepared_tool
        from ares_r.motion.a0_transit import speed_for
        request = dict(arm='right', frame='BODY', pose=pose, translation_unit='m', rotation_unit='rad',
                       control_mode='JAKA_MOVEL', linear_speed_mm_s=speed_for(stage).linear_speed_mm_s,
                       a0_transit=stage, a0_run_id=self.out.parent.name)
        if binding is not None:
            request['saved_pose_binding'] = binding
        else:
            request.update(base_monitor_mode='BODY_LOCAL_SLAM_DIAGNOSTIC',
                           native_velocity_rad_s=.12, native_acceleration_rad_s2=.10)
        plan = self.source.rpc('manual_pose_prepare', request)
        require_prepared_tool(self.root, plan)
        receipt = json.loads((self.root/'worklog/evidence/manual-pose'/plan['plan_id']/
                              'prepare/prepared.json').read_text())['manifest']
        expected = dict(stage=stage,run_id=self.out.parent.name,revision=self.transit.revision)
        if (receipt.get('a0_transit') != expected or len(receipt['target_body_m_rad']) != 6
                or not np.allclose(receipt['target_body_m_rad'], pose, atol=1e-9, rtol=0)
                or receipt['arm']!='right' or receipt['control_mode']!='JAKA_MOVEL'):
            raise RuntimeError('A0_TRANSIT_PLAN_MISMATCH')
        plan['transit'] = expected
        print('A0_TRANSIT', stage, plan['plan_id'], speed_for(stage), flush=True)
        return plan

    def move_saved(self, name, speed, *, entry=False, follow=None):
        binding = self.poses[name]
        if self.fast:
            from tcp_transition import reset_target
            saved, target = reset_target(self.root, name)
            if (saved['revision'],saved['source_sha256'],target) != (
                    binding['revision'],binding['source_sha256'],binding['target_body_m_rad']):
                raise RuntimeError('SCALE_SAVED_POSE_CHANGED: ' + name)
            transit_stage = 'align_lower' if entry else ('to_center' if name==CENTER else 'empty_return')
            if follow is not None:
                if name != CENTER or entry or self.row['ros_code'] != 'RA0P0':
                    raise ValueError('A0_INVALID_FOLLOW')
                transit_stage = 'to_center_preplace'
            if entry:
                _, align = self.entry_pose()
                if not align:
                    return self.check_at(LOWER)
            plan = self.transit_plan(transit_stage, target, saved)
            plan.update(saved_pose=saved,requested_speed=speed,speed_unit='mm/s')
        else:
            plan = self.source.rpc('saved_pose_prepare', dict(
                pose_id=name, control_mode='JAKA_MOVEL', linear_speed_mm_s=speed, entry_alignment=entry))
        fresh = plan['saved_pose']
        if (fresh['revision'], fresh['source_sha256']) != (binding['revision'], binding['source_sha256']):
            raise RuntimeError('SCALE_SAVED_POSE_CHANGED: ' + name)
        save(self.out/('align-lower-plan.json' if entry else name.split('/')[-1]+'-target-plan.json'), plan)
        if follow is not None:
            return self._execute_pair(plan, *follow)
        self.source.execute_prepared(plan)
        return self.check_at(name)

    def lift_and_preplace(self, above, speed, center_arrived):
        self.move_saved(CENTER, speed, follow=(above,center_arrived))
        self._verify_move(above, 'preplace')

    def _execute_pair(self, plan, above, center_arrived):
        # The foreground retains cancellation/ownership. Only observe milestone files
        # in the watcher. No thread may dispatch or retry a motion.
        import numpy as np
        folder = self.root/'worklog/evidence/manual-pose'/plan['plan_id']
        manifest = json.loads((folder/'prepare/prepared.json').read_text())['manifest']
        target = self.out/'target.json'
        from ares_r.motion.a0_transit import digest
        if manifest['files'].get(str(target)) != digest(target):
            raise RuntimeError('A0_UNBOUND_SCAN')
        expected, _, _ = place_route(json.loads(target.read_text())['corrected_body'],'A0')
        if not np.allclose(expected,above,atol=1e-10,rtol=0):
            raise RuntimeError('A0_PLACE_TARGET_CHANGED: preplace')
        folder = folder/'execute'
        marker = folder/'center-confirmed.json'
        self._execute_with_marker(plan,marker,center_arrived)
        if not marker.is_file() or not (folder/'preplace-execute/result.json').is_file():
            raise RuntimeError('A0_PAIR_RECEIPT_MISSING')
        proof = json.loads((folder/'preplace-execute/result.json').read_text())
        if proof.get('success') is not True or proof.get('state') != 'ARRIVED':
            raise RuntimeError('A0_PREPLACE_ARRIVAL_UNCONFIRMED')
        save(self.out/'preplace-target-plan.json',dict(plan_id=plan['plan_id'],
             segment='preplace',artifact=str(folder/'preplace-prepare/prepared.json')))
        save(self.out/'lift-preplace-timing.json',json.loads((folder/'lift-preplace-timing.json').read_text()))

    def _execute_with_marker(self,plan,marker,arrived):
        import threading
        if marker.exists():
            raise RuntimeError('SCALE_STALE_INTERMEDIATE_RECEIPT')
        done = threading.Event()
        errors = []
        def watch():
            try:
                while not done.wait(.05):
                    if marker.is_file():
                        break
                if marker.is_file():
                    arrived()
            except Exception as exc:
                errors.append(exc)
        watcher = threading.Thread(target=watch,daemon=True)
        watcher.start()
        try:
            self.source.execute_prepared(plan)
        finally:
            done.set()
            watcher.join()
        if errors:
            raise errors[0]
        if not marker.is_file():
            raise RuntimeError('SCALE_MISSING_INTERMEDIATE_RECEIPT')

    def retreat_and_return(self,retreat,arrived):
        # Release is already complete. Never send another gripper command in this plan.
        from scipy.spatial.transform import Rotation
        from tcp_transition import require_prepared_tool
        retreat_pose=[*retreat[:3,3],*Rotation.from_matrix(retreat[:3,:3]).as_euler('xyz')]
        lower=self.poses[LOWER]['target_body_m_rad']
        body=dict(arm='right',frame='BODY',pose=retreat_pose,translation_unit='m',rotation_unit='rad',
                  control_mode='JAKA_MOVEL',linear_speed_mm_s=40,base_monitor_mode='BODY_LOCAL_SLAM_DIAGNOSTIC',
                  sequence_scope='DRYER_B_V1',sequence_body_poses=[retreat_pose,lower],sequence_grippers=[])
        plan=self.source.rpc('manual_pose_prepare',body)
        require_prepared_tool(self.root,plan)
        folder=self.root/'worklog/evidence/manual-pose'/plan['plan_id']
        manifest=json.loads((folder/'prepare/prepared.json').read_text())['manifest']
        if (manifest.get('transfer_owner')!=dict(block=self.row['ros_code'],run=self.out.parent.name)
                or manifest.get('empty_segment')!=1 or 'release_start_body' not in manifest
                or manifest.get('sequence_body_poses')!=body['sequence_body_poses']):
            raise RuntimeError('SCALE_RETURN_PAIR_MISMATCH')
        save(self.out/'retreat-return-sequence-plan.json',plan)
        folder=folder/'execute'
        self._execute_with_marker(plan,folder/'retreat-confirmed.json',arrived)
        timing=json.loads((folder/'sequence-timing.json').read_text())
        save(self.out/'retreat-return-timing.json',timing)
        print('RETREAT_RETURN_GAP_S', timing['gaps_s'][0], flush=True)
        self.check_at(LOWER)

    def _fresh(self):
        stamp = self._capture
        return type(stamp) in (float,int) and 0 <= time.time()-stamp <= ADJACENT_READ_MAX_S

    def detect(self, *, verified_pose=None):
        import numpy as np
        from scipy.spatial.transform import Rotation
        from ares_r.adapters.epic import EpicClient
        from ares_r.motion.tcp_orientation import level_rotation, nearest_level_roll_branch, tcp_yaw_rad
        pose = verified_pose if self._fresh() else None
        scan_pose = CENTER if self.row['action']=='P' and self.row['ros_code']!='RA0P0' else LOWER
        if pose is None:
            pose = self.check_at(scan_pose)
        config = copy.deepcopy(self.source.load('config/system.json')['epic'])
        profile = config['task_profiles']['right_pick']
        epic_id = self.row['epic_id']
        command = f'320,2,{epic_id},1,1,0'
        profile.update(space_id=2, object_id=epic_id, camera_id=1, command=command)
        config['detection_max_attempts'] = 3
        os.environ['ARES_R_EPIC_DETECTION_AUDIT_DIR'] = str(self.out/'epic-attempts')
        client = EpicClient(config)
        try:
            detection = client._detect_profile('right_pick', 'scale:'+self.row['ros_code'])
        finally:
            client.close()
        evidence = dict(epic_command=command, scan_pose=scan_pose, raw_response=detection.raw_response,
                        error=detection.error, request_id=detection.request_id)
        save(self.out/'detection.json', evidence)
        if not detection.success:
            raise RuntimeError(f'SCALE_EPIC_DETECTION_FAILED: ID{epic_id}: {detection.error}')
        v = self.source.detection_dict(detection)['pose']['values']
        detected = validate_transform(self.base@self.source.transform_xyz_rpy(v[:3], v[3:]))
        target = detected.copy()
        target[:3, 3] += np.asarray(self.config['task_translation_body_mm'])*.001
        if self.row['action'] == 'P':
            yaw = (tcp_yaw_rad(pose[:3, :3]) if self.config['placement_yaw_mode']=='HOLD_SCAN_YAW'
                   else math.radians(self.config['placement_yaw_deg']))
            target[:3, :3] = level_rotation(yaw, nearest_level_roll_branch(pose[:3, :3]))
        target[:3, :3] = (Rotation.from_euler('xyz', self.config['task_rotation_body_deg'], degrees=True)
                           .as_matrix()@target[:3, :3])
        save(self.out/'target.json', dict(raw_body=detected.tolist(), corrected_body=target.tolist()))
        if self.row['revision'] not in FRESH_TARGET_REVISIONS and not all(
                lo <= pos <= hi for lo, pos, hi in zip(
                    self.config['target_min_body_m'], target[:3, 3], self.config['target_max_body_m'])):
            raise RuntimeError('SCALE_TARGET_OUTSIDE_COMMISSIONED_WORKSPACE')
        return target

    def grasp(self, pre, grasp):
        self.source.move_sequence([pre, grasp], self.out, 'pregrasp-advance-close', grippers=[
            dict(before_segment=0, position_raw=400), dict(before_segment=2, position_raw=0)])

    def _read_opening(self, phase):
        # Only D9 position reads have an eight-byte reply. A write with a lost ACK
        # may already have moved the fingers and must never be resubmitted.
        for attempt in range(2):
            data = self.source.rpc('manual_gripper', dict(arm='right', operation='read'))
            if data.get('state') == 'SUCCEEDED':
                value = data.get('actual_raw')
                if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1000:
                    raise RuntimeError(f'SCALE_GRIPPER_READBACK_INVALID: {value}')
                return value
            reason = str(data.get('error') or data.get('state'))
            if (attempt or data.get('state') != 'READBACK_FAILED'
                    or reason != 'right gripper response length 0, expected 8'):
                raise RuntimeError(f'SCALE_GRIPPER_READBACK_FAILED: {phase}: {reason}')
            with (self.out/'gripper-read-retries.jsonl').open('a') as log:
                log.write(json.dumps(dict(phase=phase, reason=reason, evidence=data.get('evidence_path'))) + '\n')
            time.sleep(.1)

    def check_gripper_communication(self):
        value = self._read_opening('preflight')
        save(self.out/'gripper-preflight.json', dict(actual_raw=value))

    def verify_grasp(self, name):
        readings = []
        # The native return already confirmed the endpoint. Count the following
        # independent pose check towards settling, keeping the full sample span.
        start = time.monotonic()
        credit = 0.0
        if name == 'lower-center' and self._lower_arrived_at is not None:
            credit = min(SAMPLE_TIMES[0], max(0.0, start - self._lower_arrived_at))
        self._lower_arrived_at = None
        sampled = []
        # Base each gap on the previous successful read. Never compress a
        # three-sample confirmation into a burst after RPC latency or a retry.
        due = start + SAMPLE_TIMES[0] - credit
        for index, timestamp in enumerate(SAMPLE_TIMES):
            time.sleep(max(0, due - time.monotonic()))
            try:
                value = self._read_opening(name)
            except (RuntimeError, OSError, ValueError) as error:
                save(self.out/(name+'-grasp-readback.json'), dict(actual_raw=readings, error=str(error)))
                raise
            received = time.monotonic()
            sampled.append(received - start)
            if index + 1 < len(SAMPLE_TIMES):
                due = received + (SAMPLE_TIMES[index + 1] - timestamp)
            readings.append(value)
        save(self.out/(name+'-grasp-readback.json'), dict(actual_raw=readings, settle_credit_s=credit, sample_times_s=sampled))
        if max(readings) <= 20:
            raise RuntimeError('SCALE_GRIPPER_CLOSED_EMPTY: '+str(readings))
        if not all(math.isfinite(read) and 20 < read < 380 for read in readings) or max(readings)-min(readings) > 20:
            raise RuntimeError('SCALE_GRASP_NOT_CONFIRMED: '+str(readings))

    def lift_withdraw_return(self, grasp, back):
        import numpy as np
        from scipy.spatial.transform import Rotation
        plan_id = self.source._LAST_PLAN_ID
        if not plan_id:
            raise RuntimeError('SCALE_WITHDRAW_REQUIRES_OWNED_PRECEDING_PLAN')
        limits = self.source.load('config/jaka_mini2_motion.site.json')
        lower = self.poses[LOWER]['target_body_m_rad']
        lower_base = np.linalg.inv(self.base)@self.source.transform_xyz_rpy(lower[:3], lower[3:])
        base_r = self.base[:3, :3].T
        values = [*(base_r@(grasp[:3, 3]-self.base[:3, 3])*1000),
                  *(base_r@[0, 0, 1]), *(base_r@back), *limits['lower_rad'], *limits['upper_rad'],
                  self.config['lift_clearance_mm'], *(lower_base[:3, 3]*1000),
                  *Rotation.from_matrix(lower_base[:3, :3]).as_euler('xyz'), self.transit.linear_speed_mm_s if self.fast else 100]
        values.extend(('SITE_TCP_V2', self.tool.controller_ip, self.tool.slot, *self.tool.flange_xyz_mm_rpy_rad))
        if self.fast:
            values.extend((self.transit.revision, self.transit.linear_acceleration_mm_s2,
                           self.transit.orientation_speed_rad_s, self.transit.orientation_acceleration_rad_s2))
        path = self.out/'withdraw.txt'
        path.write_text(' '.join(map(str, values)))
        stopfile = self.root/'worklog/evidence/manual-pose'/plan_id/'stop.request'
        env = dict(self.source.native_environment(), ARES_R_ABORT_FILE=str(stopfile))
        withdraw = Path(__file__).resolve().parents[1] / 'native/withdraw_flow_v32'
        if self.fast:
            from ares_r.motion.block_speed import native_binary
            withdraw = native_binary(self.root,'withdraw_a_speed_v2')
            from ares_r.motion.block_speed import bound,sidecar
            item,_=bound(self.root,self.out.parent.name,'RA0F0')
            env['ARES_SPEED_V2_NATIVE']=sidecar('RA0F0',item['settings']).strip()
        subprocess.run([str(withdraw), str(path)], check=True, env=env)
        self._lower_arrived_at = time.monotonic()

    def move(self, target, name, speed):
        import numpy as np
        from scipy.spatial.transform import Rotation
        saved, self._preplace = self._preplace, None
        if (name == 'descend' and saved is not None and self._fresh()
                and 0 <= time.monotonic()-saved[0] <= ADJACENT_READ_MAX_S):
            start = saved[1]
            print('ADJACENT_READ descend', flush=True)
        else:
            start = self.actual()
        if name == 'descend' and (np.linalg.norm(start[:2, 3]-target[:2, 3]) > .003
                                  or start[2, 3] <= target[2, 3]
                                  or Rotation.from_matrix(start[:3, :3].T@target[:3, :3]).magnitude()
                                  > math.radians(.5)):
            raise RuntimeError('SCALE_DESCENT_START_NOT_ABOVE_TARGET')
        from tcp_transition import move_from_checked_pose
        if self.fast and name in ('preplace', 'descend', 'retreat'):
            pose = [*target[:3, 3], *Rotation.from_matrix(target[:3, :3]).as_euler('xyz')]
            plan = self.transit_plan(name, pose)
            save(self.out/(name+'-target-plan.json'), plan)
            self.source.execute_prepared(plan)
        else:
            move_from_checked_pose(self.source, target, 'JAKA_MOVEL', speed, leg=name)
        self._verify_move(target, name)

    def _verify_move(self, target, name):
        import numpy as np
        from scipy.spatial.transform import Rotation
        actual = self.actual()
        if (np.linalg.norm(actual[:3, 3]-target[:3, 3]) > .003
                or Rotation.from_matrix(actual[:3, :3].T@target[:3, :3]).magnitude() > math.radians(.5)):
            raise RuntimeError('SCALE_TCP_ARRIVAL_UNVERIFIED: '+name)
        if name == 'preplace':
            self._preplace = (time.monotonic(), actual.copy())

    def release(self):
        reading = self.source.grip(400, self.out)
        if type(reading) not in (int, float) or not math.isfinite(reading) or not 0 < reading <= 1000:
            raise RuntimeError(f'SCALE_RELEASE_READBACK_INVALID: {reading}')
        save(self.out/'release-readback.json', dict(actual_raw=reading))
