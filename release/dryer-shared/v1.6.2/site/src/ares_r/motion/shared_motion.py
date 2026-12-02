"""Public parameter-driven boundary for task, ART, WebUI and ROS adapters.

Callers own the task/authorization and inject existing execution services.
This module contains no station, object ID, demo name or planning algorithm.
"""
from dataclasses import asdict
import json
from pathlib import Path
import numpy as np
from .stage_motion import MotionBackend,MotionSegment,StageMotion,CuroboDriver,digest


def segment_from_request(request):
    allowed={'schema_version','stage','arm','backend','frame','target_body','cartesian','planner'}
    if set(request)-allowed:raise ValueError('UNKNOWN_MOTION_REQUEST_FIELD')
    if request.get('schema_version')!=1 or request.get('frame','BODY')!='BODY':raise ValueError('BODY_MOTION_REQUEST_V1_REQUIRED')
    backend=MotionBackend(request['backend'])
    if backend==MotionBackend.JAKA_MOVEL:
        if request.get('planner'):raise ValueError('MOVEL_DOES_NOT_APPLY_CUROBO_CONSTRAINTS')
        speed=request.get('cartesian',{})
        keys={'linear_speed_mm_s','linear_acceleration_mm_s2','orientation_speed_rad_s','orientation_acceleration_rad_s2','speed_envelope_id'}
        if set(speed)-keys:raise ValueError('UNKNOWN_CARTESIAN_FIELD')
        segment=MotionSegment(request['stage'],request['arm'],request['target_body'],backend,**speed)
    else:
        if request.get('cartesian'):raise ValueError('CUROBO_USES_JOINT_SPEED_PROFILE_NOT_MM_S')
        segment=MotionSegment(request['stage'],request['arm'],request['target_body'],backend,planner_options=request.get('planner',{}))
    segment.validate();return segment


class SharedMotion:
    def __init__(self,*,jaka_driver=None,curobo_driver=None):
        drivers={}
        if jaka_driver is not None:drivers[MotionBackend.JAKA_MOVEL]=jaka_driver
        if curobo_driver is not None:drivers[MotionBackend.CUROBO_SERVOJ]=curobo_driver
        self.router=StageMotion(drivers)

    def prepare(self,request,out):
        segment=segment_from_request(request)
        result=self.router.prepare(segment,Path(out))
        result['shared_request_hash']=digest(request)
        result['shared_request']=json.loads(json.dumps(request,allow_nan=False))
        return result

    def execute(self,request,prepared,out):
        if prepared.get('shared_request_hash')!=digest(request):raise ValueError('MOTION_REQUEST_CHANGED_AFTER_PREPARE')
        return self.router.execute(segment_from_request(request),prepared,Path(out))


class SceneAwareStageDriver(CuroboDriver):
    """Translate shared parameters into the EXISTING SceneAwareMotionService."""
    def __init__(self,service,canonical_execute):
        self.service=service
        super().__init__(self._prepare,canonical_execute)

    def _prepare(self,segment,out):
        from .scene_aware_motion import MotionRequest,MotionGoal,MotionConstraints,OrientationMode,ScenePolicy
        options=dict(segment.planner_options or {})
        allowed={'speed_profile','planning_mode','scene_policy','orientation','yaw_target_rad',
                 'position_tolerance_m','orientation_tolerance_deg','environment_avoidance',
                 'central_exclusion','attached_object_geometry','attached_object_revision'}
        if set(options)-allowed:raise ValueError('UNSUPPORTED_CUROBO_OPTION')
        T=np.asarray(segment.target_body);mode=OrientationMode(options.get('orientation','EXPLICIT'))
        goal=MotionGoal(position_m=T[:3,3].tolist(),orientation=mode,
            explicit_rotation=T[:3,:3].tolist(),yaw_target_rad=options.get('yaw_target_rad'),
            position_tolerance_m=options.get('position_tolerance_m',.003),
            orientation_tolerance_deg=options.get('orientation_tolerance_deg',3.))
        constraints=MotionConstraints(orientation=mode,explicit_rotation=T[:3,:3].tolist(),
            environment_avoidance=options.get('environment_avoidance','AUTO'),
            central_exclusion=options.get('central_exclusion'),
            attached_object_geometry=options.get('attached_object_geometry'),
            attached_object_revision=options.get('attached_object_revision'))
        request=MotionRequest(arm=segment.arm,goal=goal,constraints=constraints,
            request_label=segment.stage,speed_profile=options.get('speed_profile','global_free_space_0_20'),
            planning_mode=options.get('planning_mode','QUALITY'),scene_policy=ScenePolicy(options.get('scene_policy','AUTO_FRESH')))
        request.validate()
        result=dict(self.service.plan(request))
        result['shared_planner_request']=asdict(request)
        return result
