"""Adapt the existing Place executor to explicit shared per-stage engines."""
from pathlib import Path
from dataclasses import asdict
import numpy as np
from ares_r.motion.stage_motion import MotionBackend,MotionSegment,StageMotion,CuroboDriver,JakaMoveLDriver

class PlaceMotionAdapter:
    def __init__(self,existing,root,profile,*,guard,invalidate,stop_file,owner_token,snapshot,direct_driver=None):
        self.existing=existing;self.profile=profile;self.original_plan=existing.plan_leg;self.original_execute=existing.execute_plan
        self.direct=direct_driver or JakaMoveLDriver(root,snapshot=snapshot,guard=guard,invalidate=invalidate,stop_file=stop_file,owner_token=owner_token)
        self.pending={}
        self.router=StageMotion({MotionBackend.JAKA_MOVEL:self.direct,MotionBackend.CUROBO_SERVOJ:CuroboDriver(self._curobo_prepare,self._curobo_execute)})
    def _curobo_prepare(self,segment,out):
        payload,label,deadline,kwargs=self.pending[segment.stage]
        return self.original_plan(payload,label,out,deadline,**kwargs)
    def _curobo_execute(self,segment,prepared,out):
        return self.original_execute(prepared,segment.stage,out,progress=self.progress)
    def plan(self,payload,label,out,deadline_s,**kwargs):
        if label not in self.profile['motion_backends']:raise ValueError('UNREGISTERED_MOTION_STAGE:'+label)
        stage=label
        mode=MotionBackend(self.profile['motion_backends'][stage]);T=np.eye(4);T[:3,3]=payload['position_m'];T[:3,:3]=payload['explicit_rotation']
        linear=self.profile['movel_profile'];speed=linear.get('stage_speed_mm_s',{}).get(label,linear['speed_mm_s'])
        segment=MotionSegment(label,payload.get('arm','right'),T.tolist(),mode,speed,linear['acceleration_mm_s2'])
        if mode==MotionBackend.JAKA_MOVEL and self.profile.get('motion_speed_profile'):
            from ares_r.motion.cartesian_speed import resolve_speed
            segment=resolve_speed(self.profile['motion_speed_profile'],label,legacy_speed_mm_s=speed,legacy_acceleration_mm_s2=linear['acceleration_mm_s2']).apply(segment)
        self.pending[label]=(payload,label,deadline_s,kwargs)
        directory=Path(out)/('backend-'+label);directory.mkdir(parents=True,exist_ok=True)
        prepared=self.router.prepare(segment,directory);prepared['stage_segment']=asdict(segment);prepared['stage_segment']['backend']=mode.value
        if self.profile.get('motion_speed_profile'):prepared['speed_profile_revision']=self.profile['motion_speed_profile']['revision']
        return prepared
    def execute(self,record,label,out,progress=None):
        self.progress=progress
        segment=MotionSegment(**record['stage_segment']);directory=Path(out)/('backend-execute-'+label) if segment.backend==MotionBackend.JAKA_MOVEL.value else Path(out)
        result=self.router.execute(segment,record,directory)
        if segment.backend==MotionBackend.JAKA_MOVEL.value:
            self.existing.save(Path(out)/(label+'.result.json'),dict(state='SUCCEEDED',motion_backend=segment.backend,arrival=result))
        return result
    def install(self):self.existing.plan_leg=self.plan;self.existing.execute_plan=self.execute
