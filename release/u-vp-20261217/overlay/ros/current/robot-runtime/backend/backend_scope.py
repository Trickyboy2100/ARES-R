"""Integrate the add-on using a scoped owner, keeping ordinary guards intact."""
import hashlib
import json
from pathlib import Path
import secrets
from u14_contract import COUNTS as U_CODES
from types import SimpleNamespace

from contracts import RESET_POSE, STRATEGY, execution_row

PIN_MANUAL = 'a881a31080df98d1da61ff8f18df00854a8068ffefa4fb8da519f6f7ceeb72d5'
PIN_SAVED = '7a2b42419018bb4a058932ba69d7aa45cc9aaa466f198219085bdfed5ad9064a'


def owner(backend, body):
    console = backend._console()
    token = body.get('demo_console_token')
    return (console.active() and console.job.get('strategy')==STRATEGY
            and isinstance(token,str) and bool(console.token)
            and not console.cancel.is_set()
            and secrets.compare_digest(token,console.token))


def patch_module(module, pin, old, new, count, **extra):
    path = Path(module.__file__)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=pin or raw.decode().count(old)!=count:
        raise RuntimeError('SLOT_BACKEND_SOURCE_CHANGED: '+str(path))
    module.__dict__.update(extra)
    exec(compile(raw.decode().replace(old,new),str(path),'exec'),module.__dict__)


def scale_gripper_owner(backend, body):
    if not owner(backend,body) or body.get('arm') != 'right':
        return False
    code = backend._console().job.get('demo_id')
    operation = body.get('operation', 'read')
    job=backend._console().job
    if code=='RV0P0':
        if operation!='set' or type(body.get('position_raw'))!=int:
            return False
        folder=Path(job['output'])/'native-run'
        # Same active console token and exact preceding arrival are required.
        if body['position_raw']!=1000:
            return False
        if (folder/'turn-arrival.json').exists():
            return (all((folder/name).exists() for name in ('RELEASE.json','withdraw-arrival.json','align-arrival.json'))
                    and not (folder/'V_PUSHER_OPEN.json').exists())
        if (folder/'RELEASE.json').exists() or not (folder/'seat-arrival.json').exists():
            return False
        import time
        from v16_contract import RELEASE_MODE
        if not (folder/'release-ready.json').exists():
            return False
        proof=json.loads((folder/'release-ready.json').read_text())
        seat=json.loads((folder/'seat-arrival.json').read_text())
        target=json.loads((folder/'targets.json').read_text())
        return (proof['run_id']==job['run_id']==target['run_id']
                and proof['request_id']==job['request_id']
                and proof['mode']==RELEASE_MODE and proof['seat_verified'] is True
                and proof['plan_id']==seat['plan_id'] and proof['detection_id']==target['detection_id']
                and 0<=time.monotonic()-proof['verified_at']<=3
                and not (folder/'result.json').exists()
                and not any((p/'stop.request').exists() for p in (folder,folder.parent)))
    if code in U_CODES:
        if operation=='read':
            return True
        if operation=='set' and body.get('position_raw')==700:
            return True
        return False
    if job.get('execution_mode')=='PRE_V1':
        return (operation=='read' or (operation=='set' and code[3]=='F'
            and code not in U_CODES and body.get('position_raw')==400))
    if operation=='read' and execution_row(job).get('family')=='dryer':
        return True
    if operation=='read' and execution_row(backend._console().job).get('family')=='dmp_v2':
        return True
    return ((code in ('RA0F0', 'RA0P0', 'RC0F0', 'RC0P0') and operation == 'read')
            or (code in ('RA0P0', 'RC0P0') and operation == 'set' and body.get('position_raw') == 400))


def install(module):
    from ares_r.motion import manual_gripper, manual_pose_backend, saved_pose_controls
    patch_module(manual_gripper, '8faf69198c19e23c168587c2a8a79e76a7ac48ccd49b34ad8f66dbe29f60a5c3', "        if console.active():\n            raise RuntimeError('任务执行中，请先停止任务后手动控制夹爪')", "        if body.get('slot_ros_owner') and not _scale_gripper_owner(backend,body):\n            raise RuntimeError('SLOT_GRIPPER_OWNER_REQUIRED')\n        if console.active() and not _scale_gripper_owner(backend,body):\n            raise RuntimeError('任务执行中，请先停止任务后手动控制夹爪')", 1,
                 _scale_gripper_owner=scale_gripper_owner)
    patch_module(manual_pose_backend,PIN_MANUAL,
                 "if backend._console().active():raise RuntimeError('DEMO_ACTIVE_STOP_FIRST')",
                 "if backend._console().active() and not _slot_owner(backend,body):raise RuntimeError('DEMO_ACTIVE_STOP_FIRST')",
                 2,_slot_owner=owner)
    manual_source=Path(manual_pose_backend.__file__).read_text()
    guard="if backend._console().active():raise RuntimeError('DEMO_ACTIVE_STOP_FIRST')"
    updated="if backend._console().active() and not _slot_owner(backend,body):raise RuntimeError('DEMO_ACTIVE_STOP_FIRST')"
    boundary=' with backend._physical_guard:\n'
    if manual_source.count(boundary)!=3:
        raise RuntimeError('SLOT_MANUAL_ATOMIC_BOUNDARY_CHANGED')
    # Only the start guards, not the finally block, share this exact following line.
    entrance=boundary+'  if backend._base_running'
    if manual_source.count(entrance)!=2:
        raise RuntimeError('SLOT_MANUAL_START_BOUNDARY_CHANGED')
    manual_source=manual_source.replace(guard,updated).replace(entrance,boundary+
        '  if body.get("slot_ros_owner") and not _slot_owner(backend,body):raise RuntimeError("STOP_REQUESTED")\n'
        '  if backend._base_running')
    pose_validation = """ manual_pose_payload(body,json.loads((Path(backend.root)/'config/robot_world.json').read_text()))"""
    if manual_source.count(pose_validation)!=1:
        raise RuntimeError('SAVED_JOINT_ZERO_PREVIEW_BOUNDARY_CHANGED')
    manual_source = manual_source.replace(pose_validation,
        """ if 'joint_preset' in body:
  from .saved_joint_zero import validate_request
  validate_request(backend.root,body)
 else:
 """+pose_validation,1)
    exec(compile(manual_source,manual_pose_backend.__file__,'exec'),manual_pose_backend.__dict__)
    patch_module(saved_pose_controls,PIN_SAVED,
                 '    result = backend.manual_pose_prepare(request)',
                 '    if _slot_owner(backend,body):\n'
                 '        request["demo_console_token"] = body["demo_console_token"]\n'
                 '        request["slot_ros_owner"] = True\n'
                 '    result = backend.manual_pose_prepare(request)',
                 1,_slot_owner=owner)

    from ares_r.motion import saved_joint_zero
    ordinary_catalog = saved_pose_controls.catalog
    ordinary_prepare = saved_pose_controls.prepare

    def common_positions(root):
        return saved_joint_zero.with_entries(root,ordinary_catalog(root))

    def prepare_common_position(backend, body):
        from tcp_transition import prepare_saved_pose
        row=saved_joint_zero.match(backend.root,body.get('pose_id'))
        if row is not None:
            return saved_joint_zero.prepare(backend,row,body)
        return prepare_saved_pose(backend, body, ordinary_prepare)

    saved_pose_controls.catalog=common_positions
    saved_pose_controls.prepare=prepare_common_position

    class SlotBackend(module.CanonicalBackend):
        def call(self, method, args=(), kwargs=None):
            if method=='slot_uvw_grip':
                from uvw_grip_owner import command
                if len(args)!=1 or kwargs or not isinstance(args[0],dict):
                    raise ValueError('UVW_GRIP_ARGUMENTS')
                return command(self,args[0],owner)
            if method in ('slot_catalog','slot_lookup_request'):
                from ares_r.ros_function_interface import request_status
                from tcp_transition import runtime_catalog
                if method=='slot_catalog' and not args and not kwargs:
                    from v16_contract import resolve
                    catalog=runtime_catalog(Path(self.root),resolve)
                    for item in catalog['functions']:
                        if item['block_id'] in ('RD1F0','RD1P0','RD2F0','RD2P0'):
                            from d_pre import catalog as add_d_pre
                            add_d_pre(Path(self.root),item)
                        if item['block_id'] in ('RD2F0','RD2P0'):
                            from d2_sieve import build_for,readiness
                            pick_d2=item['block_id']=='RD2F0'
                            if pick_d2:
                                from d2_sieve import LEFT_BACK_XY_M, LEFT_BACK_AZIMUTH_DEG
                                item.update(loaded_via='D2_LEFT_BACK',terminal_pose='right/lower_center',
                                    via_body_xy_mm=[v*1000 for v in LEFT_BACK_XY_M],
                                    via_height='MATCH_LIFT',via_forward_azimuth_deg=LEFT_BACK_AZIMUTH_DEG,
                                    return_mode='JAKA_MOVEL',pregrasp_policy='DIRECT_OR_DELAY_WRIST')
                            else:
                                from d2_sieve import LEFT_BACK_XY_M, LEFT_BACK_AZIMUTH_DEG, FETCH_MM
                                item.update(loaded_via='D2_LEFT_BACK',via_body_xy_mm=[v*1000 for v in LEFT_BACK_XY_M],
                                    via_height='MATCH_FETCH_LIFT',via_height_over_seat_mm=FETCH_MM,
                                    via_forward_azimuth_deg=LEFT_BACK_AZIMUTH_DEG)
                            from contracts import BLOCKS
                            item.update(readiness(Path(self.root),BLOCKS[item['block_id']]))
                            item.update(commissioning='SUPERVISED_TRIAL')
                            item.update(runner_build=build_for(item['block_id']),reference_block='RD1P0',offset_frame='DETECTION',
                                        clearance_mm=70 if pick_d2 else 100,required_start='right/lower_center',
                                        pre_steps=['pregrasp'] if item['block_id']=='RD2F0' else ['left_back','preplace'])
                        if not item.get('callable'):
                            continue
                        code=item['block_id']
                        from contracts import BLOCKS
                        if BLOCKS[code]['family'] in ('scale_v3','dryer','u0'):
                            item['approach_mode']='PRE_V1'
                            item['approach_terminal']='PREGRASP_REACHED' if code[3]=='F' else 'PREPLACE_REACHED'
                        if code=='RD1F0':
                            from d1_trial import BUILD as d1_build
                            item.update(runner_build=d1_build,required_start='right/lower_center',
                                        commissioning='SUPERVISED_TRIAL')
                        if code=='RD1P0':
                            from d1_place import BUILD as d1_place_build
                            item.update(runner_build=d1_place_build,required_start='right/lower_center',
                                        commissioning='SUPERVISED_TRIAL')
                        if BLOCKS[code]['family']=='dryer':
                            from b_rc2_inputs import verify_b
                            try:
                                verify_b(self.root)
                                item['runner_build']='B2.0-RC2'
                            except (OSError, RuntimeError) as err:
                                item.update(callable=False,approach_callable=False,reason=str(err))
                    return catalog
                if method=='slot_lookup_request' and len(args)==1 and not kwargs:
                    return request_status(self._console(),args[0])
                raise ValueError('SLOT_READ_ARGUMENTS_INVALID')
            if method in ('roundtrip_start', 'roundtrip_resume', 'start_pick_reset_timing', 'run_p39b',
                          'motion_execute', 'task_execute', 'demo_execute'):
                raise RuntimeError('ARES_TCP_LEGACY_MOTION_NOT_MIGRATED')
            if method == 'dispatch' and args and isinstance(args[0], str):
                from shlex import split
                command = split(args[0])
                blocked = ('execute', 'start', 'run', 'move', 'resume', 'replay')
                if command and command[0] in ('demo', 'motion', 'roundtrip', 'task', 'scheme', 'jaka'):
                    if any(part in blocked for part in command[1:]):
                        raise RuntimeError('ARES_TCP_LEGACY_MOTION_NOT_MIGRATED')
            if method == 'slot_query':
                if args or kwargs:
                    raise ValueError('SLOT_QUERY_ARGUMENTS_INVALID')
                return self._console().slot_query()
            if method in ('slot_run_status','slot_run_stop'):
                if len(args)!=1 or kwargs:
                    raise ValueError('SLOT_RUN_ARGUMENTS_INVALID')
                console=self._console()
                return (console.slot_status if method=='slot_run_status' else console.slot_stop)(args[0])
            console = getattr(self,'_demo_console',None)
            if console and console.active() and console.job.get('strategy')==STRATEGY:
                body = args[0] if args and isinstance(args[0],dict) else {}
                if method in ('joint_mirror','saved_pose_capture','run_p39b','operations_update'):
                    raise RuntimeError('SLOT_CONSOLE_OWNS_ROBOT')
                if method=='slot_u0_gripper' and console.job.get('demo_id') in U_CODES:
                    raise RuntimeError('U0_LEGACY_GRIPPER_DISABLED')
                if method=='slot_u0_gripper':
                    from u0_concrete_fetch import GRIPPER_OPEN_RAW, verify_gripper_command
                    if console.job.get('execution_mode')=='PRE_V1' and body.get('position_raw')!=GRIPPER_OPEN_RAW:
                        raise ValueError('PRE_ONLY_NO_CLOSE')
                    if console.job.get('demo_id') not in U_CODES or not owner(self,body):
                        raise RuntimeError('U0_GRIPPER_OWNER_REQUIRED')
                    raw=body.get('position_raw')
                    verify_only = body.get('verify_hold',False)
                    if (type(raw) is not int or raw not in (0,GRIPPER_OPEN_RAW)
                            or type(verify_only) is not bool or (verify_only and raw!=0)):
                        raise ValueError('U0_GRIPPER_COMMAND_INVALID')
                    from ares_r.motion.controller_read_lease import controller_read_lease
                    self.physical_status()
                    with self._physical_guard:
                        if (not owner(self,body) or self._base_running or self._physical_process is not None):
                            raise RuntimeError('U0_GRIPPER_PHYSICAL_OWNER_BUSY')
                        if not verify_only:
                            console.slot_dispatch=True
                        provider=SimpleNamespace(root=self.root,config=self.dispatcher.config,
                            stop=SimpleNamespace(exists=console.cancel.is_set),
                            invalidate_scene=self.dispatcher.scene_invalidate)
                        stage='hold-at-center' if verify_only else ('open' if raw==GRIPPER_OPEN_RAW else 'close')
                        with controller_read_lease():
                            verify_gripper_command(provider,raw,
                                                   Path(console.job['output'])/'native-run'/('u0-gripper-'+stage+'.json'),
                                                   verify_only=verify_only)
                    return {'state':'PASS'}
                if method=='slot_abort_owned_motion':
                    with console.lock,self._physical_guard:
                        if not owner(self,body) or body.get('plan_id') not in console.slot_plans:
                            raise RuntimeError('FOREIGN_PLAN_STOP_REJECTED')
                        if self._physical_state.get('plan_id')==body['plan_id'] and self._physical_abort_path:
                            self._physical_abort_path.write_text('SLOT_MOTION_FAILURE\n')
                    return {'state':'STOP_REQUESTED'}
                if method in ('manual_pose_prepare','manual_pose_execute','saved_pose_prepare','manual_gripper'):
                    with console.lock:
                        if not owner(self,body):
                            raise RuntimeError('SLOT_CONSOLE_OWNS_ROBOT')
                        definition = execution_row(console.job)
                        move_modes = ('JAKA_MOVEL',)
                        if definition.get('family')=='v16':
                            if method=='saved_pose_prepare':
                                raise RuntimeError('V16_DIRECT_MOVEL_REQUIRED')
                            if method=='manual_pose_prepare':
                                from v16_worker import check_motion
                                check_motion(body,Path(console.job['output'])/'native-run',console.job['run_id'])
                        if definition.get('family')=='u0':
                            if method=='saved_pose_prepare' or body.get('sequence_grippers'):
                                raise RuntimeError('U0_DIRECT_MOVEL_ONLY')
                            if method=='manual_pose_prepare' and (body.get('frame')!='BODY' or
                                    body.get('linear_speed_mm_s') not in ((10,70,100) if console.job.get('demo_id') in U_CODES and console.job.get('execution_mode')!='PRE_V1' else (10,100)) or 'base_monitor_mode' in body):
                                raise RuntimeError('U0_POSE_REQUEST_INVALID')
                        if method=='manual_pose_prepare' and (body.get('arm')!='right' or body.get('control_mode') not in move_modes):
                            raise RuntimeError('SLOT_RIGHT_MOTION_MODE_NOT_ALLOWED')
                        if console.job.get('execution_mode')=='PRE_V1' and method=='manual_pose_prepare':
                            if 'sequence_body_poses' in body or 'sequence_grippers' in body:
                                raise RuntimeError('PRE_ONLY_NO_CONTINUATION')
                            if body.get('a0_transit') not in (None,'align_lower','to_center_preplace'):
                                raise RuntimeError('PRE_ONLY_UNKNOWN_TRANSIT')
                        reset = definition.get('family')=='reset'
                        if reset and method in ('manual_pose_prepare','manual_gripper'):
                            raise RuntimeError('RESET_SAVED_POSE_ONLY')
                        modes = ('JAKA_MOVEL','JAKA_MOVEJ') if reset else ('JAKA_MOVEL',)
                        saved_poses = (definition.get('pose_id',RESET_POSE),)
                        if definition.get('ros_code') in ('RA0P0','RC0P0'):
                            saved_poses += ('right/center',)
                        if method=='saved_pose_prepare' and (body.get('pose_id') not in saved_poses
                                                            or body.get('control_mode') not in modes):
                            raise RuntimeError('SLOT_SAVED_POSE_NOT_ALLOWED')
                        if method=='manual_pose_execute' and body.get('plan_id') not in console.slot_plans:
                            raise RuntimeError('FOREIGN_PLAN_EXECUTION_REJECTED')
                        if method=='manual_gripper' and body.get('arm')!='right':
                            raise RuntimeError('SLOT_RIGHT_GRIPPER_ONLY')
                        run_id=console.job['run_id']
                        if method=='manual_pose_execute' or (method=='manual_gripper' and body.get('operation')=='set'):
                            console.slot_dispatch=True
                    result=super().call(method,[dict(body,slot_ros_owner=True)],kwargs)
                    if method in ('manual_pose_prepare','saved_pose_prepare'):
                        with console.lock:
                            if console.job.get('run_id')!=run_id or not owner(self,body):
                                raise RuntimeError('SLOT_RUN_CHANGED_DURING_PREPARE')
                            if method=='manual_pose_prepare':
                                if result.get('arm') != body['arm']:
                                    raise RuntimeError('ARES_TCP_PREPARED_ARM_CHANGED')
                                from tcp_transition import require_prepared_binding
                                require_prepared_binding(Path(self.root), result)
                            if method=='manual_pose_prepare' and body['control_mode']=='CUROBO_SERVOJ':
                                from u0_concrete_fetch import verify_prepared_transfer
                                prepare=Path(self.root)/'worklog/evidence/manual-pose'/result['plan_id']/'prepare'
                                verify_prepared_transfer(prepare,body.get('u0_grasp_quat_xyzw'))
                            console.slot_plans.add(result['plan_id'])
                    return result
            if method == 'demo_console_status':
                console = self._console()
                with console.lock:
                    diag = console.job.get('failure_diagnostics')
                    if isinstance(diag, dict):
                        diag.setdefault('phase', diag.get('stage') or 'UNKNOWN')
                        diag.setdefault('reason', diag.get('message') or '')
            return super().call(method,args,kwargs)

    module.CanonicalBackend=SlotBackend
