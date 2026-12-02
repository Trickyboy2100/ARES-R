"""Explicit manual gripper commands through the canonical device owner."""
import json
import math
import time
import uuid
from pathlib import Path
from ares_r.adapters.serial_gripper import SerialGripper
from ares_r.motion.controller_read_lease import controller_read_lease


def validate(body):
    arm = body.get('arm')
    if arm not in ('left', 'right'):
        raise ValueError('请选择左夹爪或右夹爪')
    operation = body.get('operation', 'read')
    if operation not in ('read', 'set'):
        raise ValueError('夹爪操作仅支持 read/set')
    raw = None
    if operation == 'set':
        value = body.get('position_raw')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or int(value) != value or not 0 <= value <= 1000:
            raise ValueError('夹爪开度必须为0–1000整数')
        raw = int(value)
        if body.get('authorization') != 'SET MANUAL GRIPPER':
            raise PermissionError('需要明确的手动夹爪指令')
    return arm, operation, raw


def command(backend, body):
    arm, operation, raw = validate(body)
    backend.roundtrip.check_physical_access(body)
    if backend._console().active():
        raise RuntimeError('任务执行中，请先停止任务后手动控制夹爪')
    backend.physical_status()
    config = backend.dispatcher.config['grippers'][arm]
    record = dict(arm=arm, operation=operation, target_raw=raw, at_unix=time.time(), motion_sent=False)
    path = Path(backend.root)/'worklog/evidence/manual-gripper'/(uuid.uuid4().hex+'.json')
    with backend._physical_guard:
        if backend._base_running or backend._physical_process is not None:
            raise RuntimeError('其他运动正在占用设备')
        with controller_read_lease():
            device = SerialGripper(arm, config)
            if operation == 'set':
                # Invalidate before I/O: an interrupted serial write has unknown outcome.
                backend.dispatcher.scene_invalidate('MANUAL_GRIPPER_CHANGED:'+arm)
                path.parent.mkdir(parents=True, exist_ok=True)
                record['state'] = 'DISPATCHING'
                path.write_text(json.dumps(record, ensure_ascii=False, indent=2))
                try:
                    record['motion_sent'] = 'UNKNOWN'
                    device.move_to(raw)
                    record['motion_sent'] = True
                    time.sleep(.75)
                except Exception as exc:
                    record.update(state='UNKNOWN', error=str(exc))
                    path.write_text(json.dumps(record, ensure_ascii=False, indent=2))
                    raise
            try:
                actual = device.position()
                record.update(state='SUCCEEDED', actual_raw=actual, actual_percent=actual/10,
                              target_reached=None if raw is None else abs(actual-raw)<=20)
            except Exception as exc:
                record.update(state='READBACK_FAILED', error=str(exc))
            if operation == 'set':
                path.write_text(json.dumps(record, ensure_ascii=False, indent=2))
                record['evidence_path'] = str(path)
            # An object may stop closure before target; do not retry or infer a grasp.
            return record
