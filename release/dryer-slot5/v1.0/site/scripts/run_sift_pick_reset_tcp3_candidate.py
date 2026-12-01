"""AC0F0-02 TCP3 candidate: distinct input binding, unchanged task runner."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from ares_r.manipulation.task_contract import (TASK_ID, TASK_SOURCES, TCP3_ID10_CANDIDATE,
    bind_task_with_frozen_inputs, task_sender, verify_task)
from ares_r.demos.sift_candidate_release import PROOF, SEGMENTS, ready
from run_shaiwang_stage1 import main as run_stage1

CANDIDATE=TCP3_ID10_CANDIDATE
MANIFEST='demos/right_arm_sift_pick_reset_tcp3_v2/pinned_inputs.json'
EXPECTED_TCP_MM_RAD=(1.3799999952316284,-3.052999973297119,189.26100158691406,
                    0.014451326364638237,-0.05307546062235577,1.472412098750481)

def load(path):
    return json.loads(Path(path).read_text())

def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def required_inputs(root):
    outer=root/'demos/right_arm_sift_pick_lift_replace_reset_v1/pinned_inputs.json'
    inner=root/'demos/right_arm_pick_lift_replace_reset_v1/pinned_inputs.json'
    return set(load(outer)['sha256'])|set(load(inner)['sha256'])|set(TASK_SOURCES)|{
        'scripts/run_sift_pick_reset_tcp3_candidate.py','scripts/validate_task_native_offline.py',
        'src/ares_r/manipulation/sift_fixture_exit.py',
        'src/ares_r/demos/sift_candidate_release.py'}

def current_station(root):
    station=load(root/'config/manipulation_stations.json')['stations']['SIFT-BLC-GRSP']
    if station.get('role')!='GRASP' or not isinstance(station.get('slam_pose'),dict):
        raise ValueError('SIFT_C0_STATION_NOT_REGISTERED')
    return station

def freeze_site_inputs(root):
    value=dict(candidate=CANDIDATE,tool_id=3,tool_mm_rad=list(EXPECTED_TCP_MM_RAD),
               station=current_station(root),native_sender_sha256=file_sha(task_sender(root)),
               sha256={name:file_sha(root/name) for name in sorted(required_inputs(root))})
    with (root/MANIFEST).open('x') as stream:
        json.dump(value,stream,indent=2)

def verify_candidate(root):
    manifest=load(root/MANIFEST)
    if manifest.get('candidate')!=CANDIDATE or manifest.get('tool_id')!=3:
        raise ValueError('SIFT_CANDIDATE_IDENTITY_CHANGED')
    if manifest.get('tool_mm_rad')!=list(EXPECTED_TCP_MM_RAD):
        raise ValueError('SIFT_CANDIDATE_TCP3_BINDING_CHANGED')
    pins=manifest['sha256']
    if set(pins)!=required_inputs(root):
        raise ValueError('SIFT_CANDIDATE_FROZEN_INPUT_SET_CHANGED')
    for name,expected in pins.items():
        path=(root/name).resolve()
        if root not in path.parents or file_sha(path)!=expected:
            raise ValueError('SIFT_CANDIDATE_FROZEN_INPUT_CHANGED: '+name)
    if current_station(root)!=manifest.get('station'):
        raise ValueError('SIFT_CANDIDATE_STATION_CHANGED')
    if file_sha(task_sender(root))!=manifest.get('native_sender_sha256'):
        raise ValueError('SIFT_CANDIDATE_NATIVE_ASSET_CHANGED')
    return pins

def verify_tool(tool_id,values):
    if (tool_id!=3 or not isinstance(values,(tuple,list)) or len(values)!=6 or
        any(not math.isfinite(v) or abs(v-ref)>1e-6 for v,ref in zip(values,EXPECTED_TCP_MM_RAD))):
        raise ValueError('SIFT_CANDIDATE_EXPECTS_RECALIBRATED_TCP3')

def bind_candidate(prepared,root):
    pins=verify_candidate(root)
    request=load(prepared/'pregrasp/planner_request.json')
    if request.get('sift_candidate')!=CANDIDATE:
        raise ValueError('SIFT_NATIVE_REQUEST_VERSION_MISMATCH')
    verify_tool(request.get('controller_tool_id'),request.get('controller_tool_pose_mm_rad'))
    manifest=load(prepared/'native-manifest.json')
    names={row['segment'] for row in manifest['segments']}
    if names!=SEGMENTS or manifest.get('pending_segments'):
        raise ValueError('SIFT_CANDIDATE_NATIVE_SEGMENTS_MISSING')
    for name in names:
        header,tool,*_= (prepared/'native'/(name+'.native.txt')).read_text().splitlines()
        verify_tool(int(header.split()[4]),list(map(float,tool.split())))
    return bind_task_with_frozen_inputs(prepared,root,pins,candidate=CANDIDATE)

def record_dryrun(root, prepared):
    verify_candidate(root)
    prepared=prepared.resolve()
    if (root/'worklog/evidence/demo-runs'/TASK_ID not in prepared.parents or
            (prepared/'execution').exists()):
        raise ValueError('SIFT_RELEASE_REQUIRES_PRIVATE_NO_MOTION_RUN')
    task=verify_task(prepared,root)
    if task['epic_object_id']!=10:
        raise ValueError('SIFT_RELEASE_REQUIRES_ID10')
    req=load(prepared/'pregrasp/planner_request.json')
    verify_tool(req.get('controller_tool_id'),req.get('controller_tool_pose_mm_rad'))
    proof=load(prepared/'lift230-validation.json')
    manifest=load(prepared/'native-manifest.json')
    if (not proof.get('passed') or not load(prepared/'reset-center-validation.json')['collision_free']
            or manifest.get('pending_segments') or manifest.get('physical_motion') is not False
            or manifest.get('execution_allowed') is not False):
        raise ValueError('SIFT_RELEASE_REQUIRES_COMPLETE_GEOMETRY_AND_NATIVE_PREPARATION')
    output=prepared/'candidate-native-static-validation'
    subprocess.run([sys.executable,str(root/'scripts/validate_task_native_offline.py'),
                    '--prepared',str(prepared),'--output',str(output)],
                   cwd=root,check=True)
    validated=load(output/'validation.json')
    expected={name+'.native.txt' for name in SEGMENTS}
    if validated['all_six_valid'] is not True or {r['segment'] for r in validated['segments']}!=expected:
        raise RuntimeError('SIFT_RELEASE_NATIVE_STATIC_VALIDATION_FAILED')
    value=dict(candidate=CANDIDATE,mode='PLANNING_AND_NATIVE_VALIDATE_ONLY',
               physical_motion=False,object_id=10,tool_id=3,validated_segments=sorted(SEGMENTS),
               inputs_sha256=file_sha(root/MANIFEST),scene_snapshot_id=manifest['scene_snapshot_id'],
               pointcloud_sha256=manifest['pointcloud_sha256'],prepared=str(prepared),
               static_validation=str(output/'validation.json'))
    with (root/PROOF).open('x') as stream:json.dump(value,stream,indent=2)

def main():
    if sys.argv[1:]==['--freeze-inputs']:
        freeze_site_inputs(ROOT);return
    if len(sys.argv)==3 and sys.argv[1]=='--record-dryrun':
        record_dryrun(ROOT,Path(sys.argv[2]));return
    if '--execute' in sys.argv:
        if not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN') or '--prepared' in sys.argv or any(a.startswith('--prepared=') for a in sys.argv):
            raise PermissionError('SIFT_CANDIDATE_REQUIRES_CONSOLE_AND_FRESH_PREPARE')
        if not ready(ROOT):raise PermissionError('AC0F0_02_SITE_PREFLIGHT_NOT_READY')
    verify_candidate(ROOT)
    run_stage1(binder=bind_candidate,candidate=CANDIDATE)

if __name__=='__main__':
    main()
