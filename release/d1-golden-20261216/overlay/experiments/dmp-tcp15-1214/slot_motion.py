"""Pure geometry shared by dryer fetch/place; no hardware calls."""
import math
import numpy as np
from scipy.spatial.transform import Rotation
from slot_parameters import clearance_mm, motion_profile


def slot_path(number, grasp):
    grasp = np.asarray(grasp, dtype=float)
    if grasp.shape != (4,4) or not np.isfinite(grasp).all():
        raise ValueError('Invalid grasp transform')
    profile = motion_profile(number)
    front = grasp[:3,2].copy()  # Physical gripper forward axis is TCP Z.
    back = -front.copy(); back[2] = 0
    if np.linalg.norm(back) < .9:
        raise ValueError('Expected nearly horizontal approach')
    back /= np.linalg.norm(back)
    above = grasp.copy(); above[2,3] += clearance_mm()/1000
    extra = np.array([0., -profile['right_shift_mm']/1000, 0.])  # BODY right = -Y
    displacement = .100*back + extra
    clearance = above.copy(); clearance[:3,3] += displacement
    yaw_delta = 0.
    if profile['heading'] == 'OPPOSITE_DIAGONAL':
        desired = math.atan2(-displacement[1],-displacement[0])
        current = math.atan2(front[1],front[0])
        yaw_delta = (desired-current+math.pi)%(2*math.pi)-math.pi
        clearance[:3,:3] = Rotation.from_rotvec([0,0,yaw_delta]).as_matrix() @ grasp[:3,:3]
    pre = grasp.copy(); pre[:3,3] -= .055*front
    # Approach at raised height first; descent is always vertical with grasp orientation.
    approach = [above,grasp] if profile['name']=='STANDARD' else [clearance,above,grasp]
    return dict(profile=profile, pre=pre, above=above, clearance=clearance, grasp=grasp,
                retreat=pre.copy(), place_approach=approach, back_body=back,
                extra_body_m=extra, yaw_delta_rad=yaw_delta)


def geometry_record(path):
    return {k: ([v.tolist() for v in value] if k=='place_approach' else value.tolist()
                if isinstance(value,np.ndarray) else value) for k,value in path.items()}
