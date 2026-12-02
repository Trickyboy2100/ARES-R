"""Read-only controller IK preflight. This entrypoint has NO execution branch."""
import hashlib,json,os,sys,time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'release/function-AA0P0'),str(ROOT/'release/function-AA0F0')]
from biased_place import load_profile,apply_orientation_bias
from ares_r.motion.stage_motion import MotionSegment,JakaMoveLDriver
from ares_r.motion.mirror_native import snapshot
from ares_r.manipulation.task_contract import center_goal
from base_monitor import BaseMonitor
out=ROOT/'worklog/evidence/2026-11-18-AA0P0-V11-readonly'/str(time.time_ns());out.mkdir(parents=True)
params,bias,calibration=load_profile(ROOT);monitor=BaseMonitor(None).start()
try:
 monitor.wait_ready();yield_T=np.array(params['scan_yield_pose']['T_body_tcp']);yield_T[:3,:3]=apply_orientation_bias(yield_T[:3,:3],bias)
 c=center_goal(ROOT);center=np.eye(4);center[:3,:3]=c['explicit_rotation'];center[:3,3]=c['position_m']
 driver=JakaMoveLDriver(ROOT,snapshot=lambda side:snapshot(ROOT/'native/jaka_joint_mirror',side),guard=lambda:monitor.snapshot(),invalidate=lambda _:(_ for _ in ()).throw(AssertionError('NO_EXECUTION_OR_INVALIDATION_ALLOWED')),stop_file=out/'stop',owner_token='READONLY_CONTROLLER_IK_ONLY')
 result=[]
 for name,pose in [('scan_yield',yield_T),('center',center)]:
  start=time.monotonic();segment=MotionSegment(name,'right',pose.tolist(),'JAKA_MOVEL',**dict(linear_speed_mm_s=params['movel_profile']['speed_mm_s'],linear_acceleration_mm_s2=params['movel_profile']['acceleration_mm_s2']))
  prepared=driver.prepare(segment,out/name)
  result.append(dict(stage=name,prepare_s=time.monotonic()-start,manifest_hash=prepared['manifest_hash'],target_body=pose.tolist(),goal_joints_rad=prepared['manifest']['goal_joints_rad'],motion_sent=False))
 summary=dict(physical_execution=False,pointcloud_collision_checked=False,controller_ik_only=True,results=result,root=str(out),native_binary_sha256=hashlib.sha256((ROOT/'native/jaka_manual_pose').read_bytes()).hexdigest())
 summary['source_sha256']={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ['src/ares_r/motion/stage_motion.py','release/function-AA0P0/biased_place.py','release/function-AA0P0/motion_adapter.py','demos/right_arm_scale_tray_place_v1/versions/1.1/parameters.json']}
 (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary))
finally:monitor.close()
