"""Compose an explicitly scoped local rotation using the existing BODY-offset API."""
import json
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation

def compose_offset(base,raw_rotation,local_z_deg):
 values=list(base)
 if not local_z_deg:return values
 raw=np.asarray(raw_rotation,dtype=float)
 body=Rotation.from_euler('xyz',base[3:]).as_matrix()
 desired=body@raw@Rotation.from_euler('z',local_z_deg,degrees=True).as_matrix()
 return values[:3]+Rotation.from_matrix(desired@raw.T).as_euler('xyz').tolist()

def effective_offset(params,epoch,output):
 from ares_r.motion.grasp import rotation_matrix
 obs=json.loads((Path(epoch)/'manipulation_observation.json').read_text());target=obs['target']
 values=compose_offset(params['task_tcp_offset_m_rad'],rotation_matrix(*target['pose_m_rad'][3:],target['orientation_convention']),params.get('additional_tcp_local_z_deg',0))
 proof=dict(base_offset_m_rad=params['task_tcp_offset_m_rad'],additional_tcp_local_z_deg=params.get('additional_tcp_local_z_deg',0),effective_offset_m_rad=values,observation_id=obs['observation_id'],scope='AA0F0-B_ONLY')
 (Path(output)/'applied-offset.json').write_text(json.dumps(proof,indent=2)+'\n');return values
