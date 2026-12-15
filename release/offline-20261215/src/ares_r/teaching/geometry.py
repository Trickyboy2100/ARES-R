"""Tools I/O uses mm and fixed-axis XYZ degrees. Fit and transfer rigid transforms."""
import math
import numpy as np
from ares_r.adapters.epic_protocol import parse_5700_response
from ares_r.offset_frames import _rpy
from ares_r.offset_version_store import vector6
from ares_r.perception.robot_collision import transform_xyz_rpy


def matrix(pose):
    values = vector6(pose)
    return transform_xyz_rpy(values[:3],np.deg2rad(values[3:]))


def pose(t):
    return t[:3, 3].tolist() + np.rad2deg(_rpy(t[:3,:3])).tolist()


def mount(world, arm):
    row = world['arms'][arm]
    return matrix([v*1000 for v in row['base_xyz_m']] + list(map(math.degrees, row['base_rpy_rad'])))


def candidates(raw, code, world):
    data = parse_5700_response(raw)
    if (data.command_code, data.space_id, data.object_id, data.pose_type, data.status) != (
            320, 2, code, 'cartesian', 0):
        raise ValueError('需要空间 2 的 ID%d 笛卡尔成功回包' % code)
    base=mount(world,'right')
    targets=[]
    for raw_pose in data.poses:
        values=vector6(list(raw_pose[:6]))
        targets.append(dict(right_base=values,body=pose(base @ matrix(values))))
    return targets


def detect(raw, code, world, index=None):
    rows = candidates(raw,code,world)
    if len(rows)==1 and index is None:
        index=0
    if type(index) is not int or not 0<=index<len(rows):
        raise ValueError('共 %d 个候选，请选择目标' % len(rows))
    return rows[index]['body']


def relative(anchor, point):
    return pose(np.linalg.inv(matrix(anchor)) @ matrix(point))


def project(anchor, offset):
    return pose(matrix(anchor) @ matrix(offset))


def remove_tool(tip, tcp_to_tip):
    return pose(matrix(tip) @ np.linalg.inv(matrix(tcp_to_tip)))


def distance(p, q):
    a, b = matrix(p), matrix(q)
    return dict(mm=float(np.linalg.norm(a[:3,3]-b[:3,3])),
                deg=math.degrees(math.acos(np.clip((np.trace(a[:3,:3].T @ b[:3,:3])-1)/2,-1,1))))


def fit(rows):
    # Median translation, closest proper rotation to the mean of the inliers.
    mats = np.stack([matrix(r) for r in rows])
    xyz = mats[:,:3,3]
    rot = mats[:,:3,:3]
    med = np.median(xyz,axis=0)
    dev = np.linalg.norm(xyz-med,axis=1)
    def average(group):
        u,s,vt = np.linalg.svd(group.mean(axis=0))
        if s[1] < 1e-8:
            return group[0]
        return u @ np.diag([1,1,np.linalg.det(u @ vt)]) @ vt
    scores = np.einsum('nij,ij->n',rot,average(rot))
    central = rot[np.argmax(scores)]
    angles = np.rad2deg(np.arccos(np.clip((np.einsum('nij,ij->n',rot,central)-1)/2,-1,1)))
    keep = np.ones(len(rows),dtype=bool)
    if len(rows) >= 3:
        for values,floor in [(dev,1.),(angles,1.)]:
            typical = np.median(values)
            keep &= values <= typical + max(floor, 3*1.4826*np.median(np.abs(values-typical)))
    if keep.sum() <= len(rows)/2:
        keep[:] = True
    out = np.eye(4)
    out[:3,3] = np.median(xyz[keep],axis=0)
    out[:3,:3] = average(rot[keep])
    estimate = pose(out)
    errors = [distance(row,estimate) for row in rows]
    return dict(pose=estimate, count=len(rows), excluded=np.flatnonzero(~keep).tolist(),
                max_mm=max(e['mm'] for e in errors), max_deg=max(e['deg'] for e in errors))


def line(points):
    xyz = np.array([vector6(p)[:3] for p in points])
    center = xyz.mean(axis=0)
    direction = np.linalg.svd(xyz-center,full_matrices=False)[2][0]
    if np.dot(direction,xyz[-1]-xyz[0]) < 0:
        direction = -direction
    progress = (xyz-center) @ direction
    residual = xyz-center-progress[:,None]*direction
    return dict(axis=direction.tolist(), stroke_mm=float(progress[-1]-progress[0]),
                max_lateral_mm=float(np.linalg.norm(residual,axis=1).max()),
                reverse_mm=float(-np.minimum(0,np.diff(progress)).sum()))


def review(code, points, axis):
    notes = {}
    if code == 'RV0P0' and 'seat' in points:
        r = matrix(points['seat'])[:3,:3]
        notes['forward_tilt_deg'] = math.degrees(math.asin(np.clip(r[2,2],-1,1)))
        if axis in ('X','Y','Z'):
            notes['length_tilt_deg'] = math.degrees(math.asin(np.clip(r[2,'XYZ'.index(axis)],-1,1)))
    if 'clear' in points and 'turn' in points:
        r = matrix(relative(points['clear'],points['turn']))[:3,:3]
        notes['twist_deg'] = math.degrees(math.atan2(r[1,0]-r[0,1], r[0,0]+r[1,1]))
        notes['axis_change_deg'] = math.degrees(math.acos(np.clip(r[2,2],-1,1)))
    for key in ('','1','2'):
        start, end = 'push_start'+key, 'push_end'+key
        if start in points and end in points:
            notes['push_local'+key] = relative(points[start],points[end])
    if 'left_grasp' in points and 'right_grasp' in points:
        notes['right_to_left'] = relative(points['right_grasp'],points['left_grasp'])
    return notes

