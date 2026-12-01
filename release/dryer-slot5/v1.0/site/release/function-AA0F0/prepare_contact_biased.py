"""Versioned B reference correction around the unchanged first-pick preparer."""
import hashlib
import json
import os
from pathlib import Path
import sys


def bind_level_reference(profile, request, observation):
    from calibration_model import compose_offset
    from version_policy import execution_policy_version
    from ares_r.manipulation.task_tcp_offset import offset_revision
    from ares_r.motion.grasp import rotation_matrix
    from ares_r.motion.tcp_orientation import level_tolerance_deg
    import numpy as np
    parameters=json.loads(profile.read_text())
    calibration=json.loads((profile.parent/'calibration.json').read_text())
    sha=hashlib.sha256(profile.read_bytes()).hexdigest()
    if (execution_policy_version(parameters) not in ('1.2','1.3','1.4')
        or not parameters.get('task_calibrated_level_reference_enabled')
        or calibration.get('scope')!='AA0F0-B_ONLY' or calibration['parameters_sha256']!=sha):
        raise ValueError('B_LEVEL_REFERENCE_PROFILE_CHANGED')
    raw=observation['target']
    rotation=rotation_matrix(*raw['pose_m_rad'][3:],raw['orientation_convention'])
    expected=compose_offset(parameters['task_tcp_offset_m_rad'],rotation,parameters['additional_tcp_local_z_deg'])
    if not np.allclose(expected,request['task_tcp_offset_m_rad'],rtol=0,atol=1e-10):
        raise ValueError('B_LEVEL_REFERENCE_DOES_NOT_MATCH_APPLIED_BIAS')
    request['observation_id']=observation['observation_id']
    return dict(scope='AA0F0-B_ONLY',capability_version=execution_policy_version(parameters),parameters_sha256=sha,
        observation_id=observation['observation_id'],rotation_offset_revision=offset_revision(expected),
        policy='INVERSE_APPLIED_TASK_ROTATION_FOR_LEVEL_CHECK_ONLY',tolerance_deg=level_tolerance_deg())


def main():
    root=Path(__file__).resolve().parents[2]
    sys.path[:0]=[str(root/'src'),str(root/'release/function-AA0F0')]
    profile=Path(os.environ['ARES_R_AA0F0_B_PROFILE']).resolve()
    if root/'demos' not in profile.parents:raise ValueError('B_PROFILE_SCOPE_REQUIRED')
    source=root/'scripts/prepare_authorized_first_pick.py'
    text=source.read_text()
    binding="request['task_tcp_offset_revision']=offset_revision(task_offset)"
    reference="pose[:3,:3]=demo_local_rotation(pose[:3,:3],{'demo_tcp_orientation_compensation':compensation},inverse=True)"
    if text.count(binding)!=1 or text.count(reference)!=1:
        raise ValueError('B_LEVEL_REFERENCE_SOURCE_BOUNDARY_CHANGED')
    text=text.replace(binding,binding+"\n    request['task_calibrated_level_reference']=bind_level_reference(B_PROFILE,request,observation)")
    text=text.replace(reference,"pose[:3,:3]=calibrated_level_rotation(pose[:3,:3],request)")
    namespace=dict(__name__='__main__',__file__=str(source),B_PROFILE=profile,
                   bind_level_reference=bind_level_reference)
    from ares_r.manipulation.task_tcp_offset import calibrated_level_rotation
    namespace['calibrated_level_rotation']=calibrated_level_rotation
    exec(compile(text,str(source)+'[B_V12_LEVEL_REFERENCE]','exec'),namespace)


if __name__=='__main__':main()
