"""Explicit, equally ranked task motion backends. No implicit engine fallback."""
from dataclasses import dataclass
from enum import Enum
import hashlib,json,math,os,signal,subprocess,time
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from .se3 import pose_mm_rad_to_matrix
from ..perception.robot_collision import transform_xyz_rpy

class MotionBackend(str,Enum):
    CUROBO_SERVOJ='CUROBO_SERVOJ'
    JAKA_MOVEL='JAKA_MOVEL'


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def rigid(value):
    a=np.asarray(value,dtype=float)
    if a.shape!=(4,4) or not np.isfinite(a).all() or not np.allclose(a[3],[0,0,0,1],atol=1e-9) or not np.allclose(a[:3,:3].T@a[:3,:3],np.eye(3),atol=1e-7) or not np.isclose(np.linalg.det(a[:3,:3]),1):raise ValueError('RIGID_BODY_POSE_REQUIRED')
    return a

def controller_pose(target_body,arm_config):
    mount=transform_xyz_rpy(arm_config['base_xyz_m'],arm_config['base_rpy_rad'])
    t=np.linalg.inv(mount)@rigid(target_body)
    return (t[:3,3]*1000).tolist()+Rotation.from_matrix(t[:3,:3]).as_euler('xyz').tolist()

@dataclass(frozen=True)
class MotionSegment:
    stage: str
    arm: str
    target_body: object
    backend: MotionBackend
    linear_speed_mm_s: float=100.0
    linear_acceleration_mm_s2: float=200.0
    orientation_speed_rad_s: float=.2
    orientation_acceleration_rad_s2: float=.2
    speed_envelope_id: str='legacy'
    planner_options: object=None
    def validate(self):
        if self.arm not in ('left','right') or not self.stage:raise ValueError('ARM_AND_STAGE_REQUIRED')
        rigid(self.target_body);MotionBackend(self.backend)
        for value in (self.linear_speed_mm_s,self.linear_acceleration_mm_s2,self.orientation_speed_rad_s,self.orientation_acceleration_rad_s2):
            if isinstance(value,bool) or not math.isfinite(value) or value<=0:raise ValueError('MOVEL_PROFILE_OUT_OF_RANGE')
        if not self.speed_envelope_id:raise ValueError('SPEED_ENVELOPE_REQUIRED')
        if self.speed_envelope_id=='legacy' and (self.linear_speed_mm_s>100 or self.linear_acceleration_mm_s2>200 or self.orientation_speed_rad_s>.4 or self.orientation_acceleration_rad_s2>.8):raise ValueError('MOVEL_PROFILE_OUT_OF_RANGE')

class StageMotion:
    def __init__(self,drivers):self.drivers={MotionBackend(k):v for k,v in drivers.items()}
    @staticmethod
    def binding(segment):
        value=dict(stage=segment.stage,arm=segment.arm,target_body=rigid(segment.target_body).tolist(),backend=MotionBackend(segment.backend).value,linear_speed_mm_s=segment.linear_speed_mm_s,linear_acceleration_mm_s2=segment.linear_acceleration_mm_s2)
        # Preserve historical default bindings; explicit new angles are bound.
        if segment.orientation_speed_rad_s!=.2 or segment.orientation_acceleration_rad_s2!=.2:
            value.update(orientation_speed_rad_s=segment.orientation_speed_rad_s,orientation_acceleration_rad_s2=segment.orientation_acceleration_rad_s2)
        if segment.speed_envelope_id!='legacy':value['speed_envelope_id']=segment.speed_envelope_id
        if segment.planner_options is not None:value['planner_options']=segment.planner_options
        return digest(value)
    def prepare(self,segment,out):
        segment.validate();return dict(self.drivers[MotionBackend(segment.backend)].prepare(segment,Path(out)),segment_binding=self.binding(segment))
    def execute(self,segment,prepared,out):
        segment.validate()
        if prepared['motion_backend']!=MotionBackend(segment.backend).value:raise ValueError('PREPARED_BACKEND_CHANGED')
        if prepared.get('segment_binding')!=self.binding(segment):raise ValueError('PREPARED_SEGMENT_CHANGED')
        return self.drivers[MotionBackend(segment.backend)].execute(segment,prepared,Path(out))

class CuroboDriver:
    """Delegate to the single existing SceneAwareMotion/canonical execution path."""
    def __init__(self,prepare,execute):self.plan,self.send=prepare,execute
    def prepare(self,segment,out):
        return dict(self.plan(segment,out),motion_backend=MotionBackend.CUROBO_SERVOJ.value)
    def execute(self,segment,prepared,out):
        status=self.send(segment,prepared,out)
        if not isinstance(status,dict) or not (status.get('state')=='SUCCEEDED' or (status.get('success') is True and status.get('state')=='ARRIVED')):raise RuntimeError('CUROBO_EXECUTION_NOT_CONFIRMED')
        return dict(success=True,state='ARRIVED',motion_backend=MotionBackend.CUROBO_SERVOJ.value,canonical_result=status)

class JakaMoveLDriver:
    """Existing native JAKA MoveL executor; no ART command or cuRobo call.

    Native owns the same arm lock, tool/start binding, controller guards,
    SIGTERM/parent-death abort and arrival wait. This is NOT cloud avoidance.
    """
    def __init__(self,root,*,snapshot,guard,invalidate,stop_file,owner_token,clock=time.time,session=None):
        self.root=Path(root).resolve();self.snapshot=snapshot;self.guard=guard;self.invalidate=invalidate
        self.stop_file=Path(stop_file);self.owner_token=owner_token;self.clock=clock
        self.binary=self.root/'native/jaka_manual_pose'
        self.session=session
        if session is not None:
            if session.owner_token!=owner_token or Path(session.stop_file).resolve()!=Path(stop_file).resolve():raise ValueError('SESSION_OWNER_MISMATCH')
            self.binary=session.binary
            self.snapshot=session.snapshot
    def _scope(self,out):
        if not self.owner_token:raise PermissionError('CANONICAL_OWNER_REQUIRED')
        if self.root/'worklog/evidence' not in Path(out).resolve().parents:raise ValueError('SITE_EVIDENCE_REQUIRED')
        if not self.binary.is_file():raise ValueError('JAKA_MOVEL_EXECUTOR_MISSING')
        if self.stop_file.exists():raise RuntimeError('STOP_REQUESTED')
    def prepare(self,segment,out):
        segment.validate();self._scope(out);self.guard();out.mkdir(parents=True,exist_ok=True)
        if segment.planner_options:raise ValueError('MOVEL_DOES_NOT_APPLY_CUROBO_CONSTRAINTS')
        if self.session is None and (segment.speed_envelope_id!='legacy' or segment.orientation_speed_rad_s!=.2 or segment.orientation_acceleration_rad_s2!=.2):raise ValueError('EXPLICIT_ORIENTATION_SPEED_REQUIRES_SHARED_SESSION')
        if self.session is not None:self.session.validate_speed(segment)
        world=json.loads((self.root/'config/robot_world.json').read_text());config=json.loads((self.root/'config/system.json').read_text())
        actual=self.snapshot(segment.arm);target=controller_pose(segment.target_body,world['arms'][segment.arm])
        ip=config['jaka']['arms'][segment.arm]['ip']
        if actual.get('controller_ip')!=ip:raise ValueError('CONTROLLER_ARM_IDENTITY_MISMATCH')
        q=actual['actual_rad'];tool=actual['tool_mm_rad'];tid=actual['tool_id']
        for values in [q,tool,target]:
            if len(values)!=6 or not all(math.isfinite(float(v)) for v in values):raise ValueError('FINITE_START_TOOL_TARGET_REQUIRED')
        path=out/'movel-input.txt'
        def text(goal):return ' '.join(map(str,list(q)+[tid]+list(tool)+target))+f' MoveL {segment.linear_speed_mm_s} {segment.linear_acceleration_mm_s2} '+' '.join(map(str,goal))+'\n'
        path.write_text(text([0]*6))
        if self.session is None:
            read=subprocess.run([str(self.binary),'prepare',ip,str(path),str(self.stop_file)],capture_output=True,text=True,timeout=25)
            (out/'controller-ik.log').write_text(read.stdout+read.stderr)
            if read.returncode:raise RuntimeError('JAKA_CONTROLLER_IK_FAILED: '+(read.stdout+read.stderr)[-1000:])
            reply=json.loads(read.stdout.splitlines()[-1])
        else:
            with path.open('a') as stream:stream.write(f'{segment.orientation_speed_rad_s} {segment.orientation_acceleration_rad_s2}\n')
            reply=self.session.request('PREPARE',path,timeout=25,guard=self.guard)
            (out/'controller-ik.log').write_text(json.dumps(reply)+'\n')
        goal=reply['goal_joints_rad']
        if reply.get('motion_sent') is not False or len(goal)!=6 or not all(math.isfinite(v) for v in goal):raise ValueError('INVALID_CONTROLLER_IK_PROOF')
        limits=json.loads((self.root/'config/jaka_mini2_motion.site.json').read_text());margin=float(limits.get('soft_limit_margin_rad',0))
        if getattr(self.session,'d1_bounds',None) is not None:
            from . import d1_joint_policy as joint
            lower,upper=joint.bounds(joint.profile(self.root))
            if self.session.d1_bounds!=(tuple(lower),tuple(upper)) or segment.arm!='right':
                raise ValueError('DMP_V2_D1_LIMIT_BINDING')
            if any(not lo<=v<=hi for v,lo,hi in zip(goal,lower,upper)):
                raise ValueError('MOVEL_GOAL_OUTSIDE_SITE_LIMITS')
        elif any(not lo+margin<=v<=hi-margin for v,lo,hi in zip(goal,limits['lower_rad'],limits['upper_rad'])):raise ValueError('MOVEL_GOAL_OUTSIDE_SITE_LIMITS')
        path.write_text(text(goal))
        if self.session is not None:
            with path.open('a') as stream:stream.write(f'{segment.orientation_speed_rad_s} {segment.orientation_acceleration_rad_s2}\n')
        files={str(p):sha(p) for p in [path,self.binary,self.root/'config/robot_world.json',self.root/'config/jaka_mini2_motion.site.json',self.root/'config/system.json']}
        if self.session is not None:files.update({str(p):sha(p) for p in self.session.binding_files})
        manifest=dict(motion_backend=MotionBackend.JAKA_MOVEL.value,arm=segment.arm,stage=segment.stage,target_body=rigid(segment.target_body).tolist(),target_armbase_mm_rad=target,
            start_joints_rad=q,tool_id=tid,tool_mm_rad=tool,goal_joints_rad=goal,controller_ip=ip,native_input=str(path),files=files,expires_at_unix=self.clock()+300,
            linear_speed_mm_s=segment.linear_speed_mm_s,linear_acceleration_mm_s2=segment.linear_acceleration_mm_s2,pointcloud_collision_checked=False,controller_ik_checked=True)
        if self.session is not None:manifest.update(session_id=self.session.session_id,orientation_speed_rad_s=segment.orientation_speed_rad_s,orientation_acceleration_rad_s2=segment.orientation_acceleration_rad_s2,speed_envelope_id=segment.speed_envelope_id)
        value=dict(motion_backend=manifest['motion_backend'],manifest=manifest,manifest_hash=digest(manifest),plan_id='MOVEL_'+digest(manifest)[:24],plan_artifact=str(out))
        (out/'prepared.json').write_text(json.dumps(value,indent=2)+'\n')
        (out/'planner_request.json').write_text(json.dumps(dict(controller_tool_pose_mm_rad=tool,motion_backend=manifest['motion_backend'],pointcloud_collision_checked=False),indent=2)+'\n')
        return value
    def execute(self,segment,prepared,out):
        self._scope(out);self.guard();m=prepared['manifest']
        if digest(m)!=prepared['manifest_hash'] or self.clock()>m['expires_at_unix']:raise ValueError('MOVEL_PREPARATION_CHANGED_OR_EXPIRED')
        if m['arm']!=segment.arm or m['stage']!=segment.stage or not np.allclose(m['target_body'],rigid(segment.target_body),atol=1e-10,rtol=0) or m['linear_speed_mm_s']!=segment.linear_speed_mm_s or m['linear_acceleration_mm_s2']!=segment.linear_acceleration_mm_s2:raise ValueError('MOVEL_REQUEST_CHANGED')
        if self.session is not None and (m.get('session_id')!=self.session.session_id or m.get('speed_envelope_id')!=segment.speed_envelope_id or m.get('orientation_speed_rad_s')!=segment.orientation_speed_rad_s or m.get('orientation_acceleration_rad_s2')!=segment.orientation_acceleration_rad_s2):raise ValueError('MOVEL_SESSION_OR_SPEED_CHANGED')
        if any(sha(p)!=h for p,h in m['files'].items()):raise ValueError('MOVEL_BINDING_CHANGED')
        fd=os.open(Path(m['native_input']).parent/'consumed',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(fd)
        self.invalidate('JAKA_MOVEL_START');log=out/'movel-native.jsonl';out.mkdir(parents=True,exist_ok=True);process=None
        try:
            with log.open('x') as stream:
                if self.session is not None:
                    self.session.request('EXECUTE',m['native_input'],timeout=185,guard=self.guard,stream=stream)
                else:
                    process=subprocess.Popen([str(self.binary),'execute',m['controller_ip'],m['native_input'],str(self.stop_file)],stdout=stream,stderr=subprocess.STDOUT)
                    deadline=time.monotonic()+185
                    while process.poll() is None:
                        if self.stop_file.exists():raise RuntimeError('STOP_REQUESTED')
                        if time.monotonic()>deadline:raise TimeoutError('MOVEL_EXECUTION_TIMEOUT')
                        self.guard();time.sleep(.2)
                    if process.returncode:raise RuntimeError('JAKA_MOVEL_FAILED: '+log.read_text()[-1000:])
            records=[]
            for line in log.read_text().splitlines():
                try:records.append(json.loads(line))
                except ValueError:pass
            if not any(r.get('completed') is True for r in records):raise ValueError('NATIVE_ARRIVAL_PROOF_REQUIRED')
            actual=self.snapshot(segment.arm)
            from ares_r.motion.tcp_profile import calibration_matches
            if actual['tool_id']!=m['tool_id'] or not calibration_matches(actual['tool_mm_rad'],m['tool_mm_rad']):raise ValueError('MOVEL_TOOL_CHANGED')
            world=json.loads((self.root/'config/robot_world.json').read_text())['arms'][segment.arm]
            t=transform_xyz_rpy(world['base_xyz_m'],world['base_rpy_rad'])@np.asarray(pose_mm_rad_to_matrix(actual['tcp_mm_rad']))
            target=rigid(segment.target_body);position=float(np.linalg.norm(t[:3,3]-target[:3,3]));angle=float(Rotation.from_matrix(target[:3,:3].T@t[:3,:3]).magnitude()*180/np.pi)
            if position>.003 or angle>3:raise ValueError('MOVEL_ARRIVAL_OUT_OF_TOLERANCE')
            result=dict(success=True,state='ARRIVED',motion_backend=m['motion_backend'],position_error_m=position,orientation_error_deg=angle,actual_body=t.tolist(),pointcloud_collision_checked=False,native_log=str(log))
            (out/'result.json').write_text(json.dumps(result,indent=2)+'\n');return result
        except BaseException:
            if process and process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:process.wait(timeout=10)
                except subprocess.TimeoutExpired:pass  # ownership stays uncertain, never redispatch
            raise
        finally:self.invalidate('JAKA_MOVEL_COMPLETE_OR_FAULT')
