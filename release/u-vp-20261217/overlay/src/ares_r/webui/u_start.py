"""Display-only lower_center comparison. No SDK login, control lease or actuator writes."""
from functools import lru_cache
import importlib.util
import json
import math
import threading
import time
import numpy as np
from scipy.spatial.transform import Rotation
from ares_r.adapters.jaka_actual import JakaActualReader
from ares_r.motion.tcp_profile import xyz_rpy_matrix,load_site_tcp

_lock=threading.Lock()
_cache=None

@lru_cache(maxsize=4)
def preset(file,mtime):
    spec=importlib.util.spec_from_file_location('u_start_reference',file)
    ref=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ref)
    return ref

def compare(root,data):
    if data['tool_id']!=15:
        return dict(state='TOOL',tool=data['tool_id'])
    if data['user_frame_id']!=0:
        return dict(state='FRAME')
    if not data['stationary']:
        return dict(state='MOVING')
    file=root/'scripts/u_lower_center.py'
    ref=preset(file,file.stat().st_mtime_ns)
    mount=json.loads((root/'config/robot_world.json').read_text())['arms']['right']
    pose=data['base_mm_deg']
    body=xyz_rpy_matrix(mount['base_xyz_m']+mount['base_rpy_rad'])@xyz_rpy_matrix(
        list(pose[:3])+np.deg2rad(pose[3:]).tolist(),mm=True)
    target=xyz_rpy_matrix(ref.POSE)
    mm=float(np.linalg.norm(body[:3,3]-target[:3,3])*1000)
    angle=math.degrees(Rotation.from_matrix(body[:3,:3].T@target[:3,:3]).magnitude())
    q=np.asarray(data['joint_actual_position_rad'])
    if q.shape!=(6,) or not np.isfinite(q).all():
        raise ValueError('invalid joint vector')
    # Absolute turns matter. Never wrap a difference through ±180 degrees.
    delta=q-np.asarray(ref.Q)
    tcp_ok=mm<=.5 and angle<=.1
    joints_ok=max(abs(delta))<=.000873
    state=('AT_START' if joints_ok else 'BRANCH') if tcp_ok else ('TOOL_MISMATCH' if joints_ok else 'AWAY')
    return dict(state=state,tool=15,distance_mm=mm,rotation_deg=angle,
                actual_deg=np.degrees(q).tolist(),target_deg=np.degrees(ref.Q).tolist(),
                joint_max_deg=math.degrees(max(abs(delta))),axis=int(np.argmax(abs(delta)))+1)

def last_grip_error(root):
    try:
        job=json.loads((root/'worklog/runtime/demo-console/job.json').read_text())
        rid=job['run_id']
        if (job['state']!='FAULT' or job.get('demo_id') not in ('RU0F0','RU0F1','RU0F2','RU0F3')
            or 'UVW_TELEMETRY_INVALID' not in str(job.get('failure_diagnostics',''))
            or len(rid)!=32 or any(c not in '0123456789abcdef' for c in rid)):
            return
        log=root/'worklog/evidence/demo-console'/rid/'native-run/continuous-grip.jsonl'
        sample=json.loads(log.read_text().splitlines()[-1])
        if sample.get('arm')=='right' and sample['actual_raw']>1000:
            return dict(code=job['demo_id'],raw=sample['actual_raw'],at=sample['at_unix'])
    except (KeyError,OSError,TypeError,ValueError,IndexError):
        pass

def status(root):
    global _cache
    with _lock:
        if _cache and time.monotonic()-_cache[0]<.8:
            return _cache[1]
        try:
            with JakaActualReader(load_site_tcp(root).right.controller_ip) as reader:
                result=compare(root,reader.read(include_pose=True))
        except Exception as exc:
            result=dict(state='UNKNOWN',reason=str(exc)[:150])
        result.update(at=time.time(),last_grip_error=last_grip_error(root))
        _cache=(time.monotonic(),result)
        return result
