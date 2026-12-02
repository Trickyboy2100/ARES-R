"""BODY-frame constant-orientation translation through the shared motion router.

Scene/contact policy remains the caller's responsibility. No implicit path
clamping, controller switch, retry, bypass, or tool-frame reinterpretation.
"""
import json
from pathlib import Path
import numpy as np
from .stage_motion import MotionSegment,MotionBackend
from .se3 import pose_mm_rad_to_matrix
from ..perception.robot_collision import transform_xyz_rpy


def execute_body_translation(router,driver,root,arm,stage,vector_m,out,*,speed_profile,required_tool_id):
    root=Path(root);out=Path(out)
    vector=np.asarray(vector_m,dtype=float)
    if vector.shape!=(3,) or not np.isfinite(vector).all():raise ValueError('FINITE_BODY_VECTOR_REQUIRED')
    distance=float(np.linalg.norm(vector))*1000
    if not 1<=distance<=200:raise ValueError('BODY_TRANSLATION_OUT_OF_RANGE')
    speed_profile.validate()
    if speed_profile.linear_speed_mm_s>50:raise ValueError('CONTACT_TRANSLATION_SPEED_OUT_OF_RANGE')
    actual=driver.snapshot(arm)
    if actual['tool_id']!=required_tool_id:raise ValueError('TRANSLATION_TOOL_CHANGED')
    world=json.loads((root/'config/robot_world.json').read_text())['arms'][arm]
    start=transform_xyz_rpy(world['base_xyz_m'],world['base_rpy_rad'])@np.asarray(pose_mm_rad_to_matrix(actual['tcp_mm_rad']))
    goal=start.copy();goal[:3,3]+=vector
    segment=speed_profile.apply(MotionSegment(stage,arm,goal.tolist(),MotionBackend.JAKA_MOVEL))
    prepared=router.prepare(segment,out/('shared-'+stage+'-prepare'))
    # Keep the existing endpoint-average joint-speed precheck; this is not a
    # bound on peak velocity along a nonlinear internal controller path.
    limits=json.loads((root/'config/jaka_mini2_motion.site.json').read_text())
    predicted=np.abs(np.asarray(prepared['manifest']['goal_joints_rad'])-prepared['manifest']['start_joints_rad'])/(distance/speed_profile.linear_speed_mm_s)
    if np.any(predicted>np.asarray(limits['max_velocity_rad_s'])):raise ValueError('TRANSLATION_PREDICTED_JOINT_RATE')
    result=router.execute(segment,prepared,out/('shared-'+stage+'-execute'))
    delta=(np.asarray(result['actual_body'])[:3,3]-start[:3,3])*1000
    record=dict(mode='CONTROLLER_LINEAR_MOVE_SHARED_SESSION',api='linear_move',
        requested_body_vector_m=vector.tolist(),requested_travel_mm=distance,
        actual_body_delta_mm=delta.tolist(),delta_error_mm=float(np.linalg.norm(delta-vector*1000)),
        speed_mm_s=speed_profile.linear_speed_mm_s,speed_profile_revision=speed_profile.revision,
        predicted_endpoint_average_joint_rate_rad_s=predicted.tolist(),arrival=result)
    (out/(stage+'.direct-move.json')).write_text(json.dumps(record,indent=2)+'\n')
    if record['delta_error_mm']>3:raise ValueError('TRANSLATION_DISPLACEMENT_OFF')
    return record
