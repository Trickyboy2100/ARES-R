"""Measured C0 slot-mouth contact: one observed primitive, outward pairs only."""
import hashlib
import json
from pathlib import Path

import numpy as np

from .task_contract import TCP3_ID10_CANDIDATE

CENTER_BODY_M = np.array([.62925, -.1720, 1.0312])
MAX_CENTER_DISTANCE_M = .004
MAX_LIFT_M = .045


def content_digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),
                                     allow_nan=False).encode()).hexdigest()


def observe_slot_exit(epoch, request):
    root = Path(epoch)
    obs = json.loads((root/'manipulation_observation.json').read_text())
    if (obs.get('transaction_state')!='COMMITTED' or obs.get('detection_command')!='320,2,10,1,1,0'
            or obs.get('scene_snapshot_id')!=request['scene_snapshot_id']):
        raise ValueError('SIFT_SLOT_EXIT_OBSERVATION_NOT_BOUND')
    p = root/'live_scene/scene/support_decomposition.json'
    matches = []
    for row in json.loads(p.read_text())['primitives']:
        name = 'observed_'+row['primitive_id']
        if (row.get('semantic')=='PROTRUDING_OBSTACLE' and 1<=row.get('point_count',0)<=15
                and np.linalg.norm(np.asarray(row['center_m'])-CENTER_BODY_M)<=MAX_CENTER_DISTANCE_M
                and np.all(np.asarray(row['dims_m'])<=np.array([.016,.029,.012]))
                and name in request['compiled_scene']['cuboids']):
            matches.append((name,row))
    if len(matches)>1:
        raise ValueError('SIFT_SLOT_EXIT_ASSOCIATION_AMBIGUOUS')
    if not matches:
        return None
    name, row = matches[0]
    scene=load_json(p.parent/'scene_report.json')
    manifest=load_json(scene['fresh_manifest'])
    scope=request['manipulation_contact_scope']
    if (scene['snapshot_id']!=scope['scene_snapshot_id']
            or manifest['source']['sha256']!=scope['pointcloud_sha256']):
        raise ValueError('SIFT_SLOT_RAW_GEOMETRY_SOURCE_CHANGED')
    raw_path=Path(manifest['artifact_npz'])
    with np.load(raw_path,allow_pickle=False) as artifact:
        raw=artifact['points_body_m']
    lo,hi=np.asarray(row['observed_bounds_m'])
    points=raw[np.all((raw>=lo-1e-6)&(raw<=hi+1e-6),axis=1)]
    # Use every acquired point in this measured region, not only the handful
    # remaining in the downsampled decomposition. Retain the sensor inflation.
    if not 0<len(points)<=10000 or not np.isfinite(points).all():
        raise ValueError('SIFT_SLOT_RAW_POINTS_MISSING_OR_OUT_OF_SCOPE')
    inflation=float(row['inflation_m'])
    if not .007<=inflation<=.03:
        raise ValueError('SIFT_SLOT_SENSOR_INFLATION_INVALID')
    value=dict(policy=TCP3_ID10_CANDIDATE, stage='lift', object_id=name,
                scene_snapshot_id=obs['scene_snapshot_id'], pointcloud_sha256=obs['pointcloud_sha256'],
                observation_id=obs['observation_id'], center_body_m=row['center_m'],
                observed_points=row['point_count'], max_lift_m=MAX_LIFT_M,
                raw_points_body_m=points.tolist(), sensor_inflation_m=inflation,
                source_npz_sha256=hashlib.sha256(raw_path.read_bytes()).hexdigest())
    return dict(value,revision=content_digest(value))


def load_json(path):
    return json.loads(Path(path).read_text())


def approved_slot_obstacle(request, world, segment):
    rule = request.get('sift_slot_exit')
    if not rule or segment!='lift':
        return None
    scope = request['manipulation_contact_scope']
    name = rule['object_id']
    core=dict(rule); revision=core.pop('revision',None)
    points=np.asarray(rule['raw_points_body_m'])
    if (request.get('sift_candidate')!=TCP3_ID10_CANDIDATE
            or rule.get('policy')!=TCP3_ID10_CANDIDATE or rule.get('stage')!='lift'
            or not name.startswith('observed_') or name in scope['target_object_ids']
            or rule.get('max_lift_m')!=MAX_LIFT_M or not 1<=rule.get('observed_points',0)<=15
            or any(rule[key]!=scope[key] for key in ('scene_snapshot_id','pointcloud_sha256'))
            or np.linalg.norm(np.asarray(world[name]['center_body_m'])-CENTER_BODY_M)>MAX_CENTER_DISTANCE_M
            or revision!=content_digest(core) or points.ndim!=2 or points.shape[1]!=3
            or not 0<len(points)<=10000 or not np.isfinite(points).all()
            or not .007<=rule.get('sensor_inflation_m',0)<=.03):
        raise ValueError('SIFT_SLOT_EXIT_BINDING_CHANGED')
    return name


def certified_opening_raw(clearances_m):
    """Largest contiguous safe prefix of 0,5,...,40% (with linkage padding)."""
    if len(clearances_m)!=9:
        raise ValueError('SIFT_SLOT_EXPECTS_NINE_OPENING_SAMPLES')
    safe=None
    for index,gap in enumerate(clearances_m):
        if not np.isfinite(gap) or gap<=0:
            break
        safe=index*50
    if safe is None:
        raise RuntimeError('SIFT_SLOT_RAW_POINTS_BLOCK_CLOSED_GRIPPER')
    return safe


def verify_opening_for_slot(proof, readbacks):
    limit=proof['validated_max_opening_raw']
    values=[r.get('position_raw') for r in readbacks]
    if not 0<=limit<=400 or not values or any(type(v) is not int or not 0<=v<=limit for v in values):
        raise RuntimeError('SIFT_SLOT_GRIPPER_OPENING_OUTSIDE_VERIFIED_ENVELOPE')


