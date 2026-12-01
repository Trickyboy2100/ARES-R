"""Explicit user pose conversion; no detection, planning or motion side effects."""
import math
import numpy as np
from scipy.spatial.transform import Rotation
from .scene_aware_motion import OrientationMode
from ..perception.robot_collision import transform_xyz_rpy

def manual_pose_payload(body,world):
 arm=body.get('arm')
 if arm not in ('left','right'):raise ValueError('ARM_REQUIRED')
 frame=body.get('frame','BODY');unit=body.get('translation_unit','mm');angle=body.get('rotation_unit','deg')
 if frame not in ('BODY','LEFT_BASE','RIGHT_BASE'):raise ValueError('INVALID_POSE_FRAME')
 if unit not in ('m','mm') or angle not in ('rad','deg'):raise ValueError('INVALID_POSE_UNITS')
 raw=body['pose'];v=np.asarray(raw,dtype=float)
 if v.shape!=(6,) or not np.isfinite(v).all():raise ValueError('FINITE_XYZ_RPY_REQUIRED')
 xyz=v[:3]*(.001 if unit=='mm' else 1);rpy=v[3:]*(math.pi/180 if angle=='deg' else 1)
 T=transform_xyz_rpy(xyz,rpy)
 if frame!='BODY':
  source='left' if frame=='LEFT_BASE' else 'right';b=world['arms'][source]
  T=transform_xyz_rpy(b['base_xyz_m'],b['base_rpy_rad'])@T
 pose=T[:3,3].tolist()+Rotation.from_matrix(T[:3,:3]).as_euler('xyz').tolist()
 return dict(arm=arm,position_m=pose[:3],goal_pose_body_m_rad=pose,orientation='EXPLICIT',explicit_rotation=T[:3,:3].tolist(),
  source='MANUAL_SIX_DOF_POSE',manual_input=dict(frame=frame,translation_unit=unit,rotation_unit=angle,pose=v.tolist()),
  request_label='MANUAL_POSE_'+arm.upper(),scene_policy='FORCE_RESCAN',speed_profile=body.get('speed_profile','global_free_space_0_20'),planning_mode=body.get('planning_mode','FAST'),
  environment_avoidance=body.get('environment_avoidance','ON'),central_exclusion=body.get('central_exclusion',False))
