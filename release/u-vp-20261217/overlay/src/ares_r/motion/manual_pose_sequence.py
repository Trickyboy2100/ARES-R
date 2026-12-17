"""Task-scoped pick/place MoveL sequences under the canonical manual task owner."""
import json,math,time
from pathlib import Path
from .stage_motion import StageMotion, MotionSegment, MotionBackend, JakaMoveLDriver, sha
from .jaka_session import JakaMotionSession
from ..perception.robot_collision import transform_xyz_rpy


def check_owner(root, owner):
    run, code = owner['run'], owner['block']
    job = json.loads((Path(root)/'worklog/runtime/demo-console/job.json').read_text())
    if not (isinstance(run,str) and len(run)==32 and all(c in '0123456789abcdef' for c in run)
            and job.get('state')=='RUNNING' and job.get('demo_id')==code
            and job.get('strategy')=='ros_slot_supervised' and job.get('run_id')==run):
        raise RuntimeError('TRANSFER_OWNER_CHANGED')


def bind_transfer(manifest,body,root):
    """Recognize the two empty legs by route, not a free-form speed override."""
    import numpy as np
    from .cartesian_speed import empty_transfer
    from .stage_motion import rigid
    from .saved_pose_tcp import reset_target
    from .tcp_profile import xyz_rpy_matrix
    owner = body['transfer_owner']
    check_owner(root,owner)
    code = owner['block']
    scale = code in ('RA0F0','RC0F0','RA0P0','RC0P0')
    slot_codes = {f'RB{(n-1)%3+1}{action}{n}' for n in range(1,7) for action in 'FP'}
    if not (scale or code in slot_codes or code in ('RD1F0','RD1P0','RD2F0','RD2P0')):
        raise ValueError('TRANSFER_BLOCK_INVALID')
    if body.get('slot_ros_owner') is not True or not body.get('demo_console_token'):
        raise ValueError('TRANSFER_SCOPE_CHANGED')
    folder = Path(root)/'worklog/evidence/demo-console'/owner['run']/'native-run'
    poses = [transform_xyz_rpy(p[:3],p[3:]) for p in manifest['sequence_body_poses']]
    grip = manifest['sequence_grippers']
    speed = manifest['sequence_speed_mm_s']
    files = []
    def match(a,b):
        if not np.allclose(a,b,atol=1e-8,rtol=0):
            raise ValueError('TRANSFER_TARGET_CHANGED')
    if code[3]=='F':
        if len(poses)!=2 or grip!=[dict(before_segment=0,position_raw=400),dict(before_segment=2,position_raw=0)]:
            raise ValueError('TRANSFER_GRIP_SEQUENCE_CHANGED')
        file = folder/('target.json' if scale else 'inputs.json')
        record = json.loads(file.read_text())
        if not scale:
            if record.get('function')!='A'+code[1:]:
                raise ValueError('TRANSFER_INPUT_OWNER_CHANGED')
            match(poses[0],rigid(record['pregrasp_body']))
        grasp=rigid(record['corrected_body' if scale else 'grasp_body'])
        pre=grasp.copy()
        pre[:3,3]-=.055*grasp[:3,2]
        match(poses[0],pre)
        match(poses[1],grasp)
        files.append(file)
        index=0
    else:
        saved,lower=reset_target(Path(root),'right/lower_center')
        source=Path(root)/saved['source']
        if sha(source)!=saved['source_sha256']:
            raise ValueError('TRANSFER_SAVED_POSE_CHANGED')
        files.append(source)
        match(poses[-1],xyz_rpy_matrix(lower))
        if scale:
            if grip or len(poses)!=2 or speed!=40:
                raise ValueError('SCALE_RETURN_SEQUENCE_CHANGED')
            files.extend(folder/n for n in ('target.json','release-readback.json','saved-poses.json'))
            saved_entry=json.loads(files[-1].read_text())['poses']['right/lower_center']
            if any(saved_entry[k]!=saved[k] for k in ('revision','source_sha256')):
                raise ValueError('TRANSFER_SAVED_POSE_CHANGED')
            released=json.loads(files[-2].read_text())['actual_raw']
            if not 380<=released<=420:
                raise RuntimeError('SCALE_RETREAT_RELEASE_UNCONFIRMED')
            start=rigid(json.loads(files[-3].read_text())['corrected_body'])
            retreat=start.copy()
            retreat[0,3]-=.040
            match(poses[0],retreat)
            manifest['release_start_body']=start.tolist()
            speed=100
        elif len(poses) not in (4,5) or grip!=[dict(before_segment=len(poses)-2,position_raw=400)]:
            raise ValueError('TRANSFER_RELEASE_SEQUENCE_CHANGED')
        index=len(poses)-1
    profile=empty_transfer(scale,speed).validate()
    manifest.update(transfer_owner=owner,empty_segment=index,empty_profile=vars(profile).copy())
    from .block_speed import sequence
    sequence(root,manifest,profile)
    if code in ('RD1F0','RD1P0'):
        from . import d1_joint_policy as joint
        proof=joint.check_transfer(root, owner, manifest)
        manifest['d1_joint_policy']=joint.REVISION
        files.extend([proof, Path(joint.__file__), Path(root)/joint.CONFIG])
    for name in ('src/ares_r/motion/cartesian_speed.py','config/motion_speed_envelopes.json','config/jaka_tcp.site.json'):
        files.append(Path(root)/name)
    for path in files:
        manifest['files'][str(path)]=sha(path)


def require_scale_pose(target,actual,stage):
    import numpy as np
    from scipy.spatial.transform import Rotation
    from .stage_motion import rigid
    a,b=rigid(target),rigid(actual)
    mm=float(np.linalg.norm(a[:3,3]-b[:3,3])*1000)
    deg=math.degrees(Rotation.from_matrix(a[:3,:3].T@b[:3,:3]).magnitude())
    if mm>3 or deg>.5:
        raise RuntimeError(f'SCALE_{stage}_UNVERIFIED: {mm:.3f}mm {deg:.3f}deg')


def verify_release_start(root,session,target):
    from .tcp_profile import xyz_rpy_matrix,load_site_tcp
    sample=session.snapshot('right')
    load_site_tcp(root).right.require(sample)
    if sample.get('controller_health_passed') is not True or sample.get('in_position') is not True:
        raise RuntimeError('SCALE_RETREAT_START_NOT_SETTLED')
    mount=json.loads((root/'config/robot_world.json').read_text())['arms']['right']
    actual=xyz_rpy_matrix(mount['base_xyz_m']+mount['base_rpy_rad'])@xyz_rpy_matrix(sample['tcp_mm_rad'],mm=True)
    require_scale_pose(target,actual,'RETREAT_START')


def dispatch_times(path,strict):
    rows=[json.loads(line) for line in path.read_text().splitlines() if line.startswith('{')]
    sent=[r for r in rows if r.get('event')=='dispatch']
    arrived=[r for r in rows if r.get('event')=='arrival']
    if not strict:
        return sent[0]['monotonic_s'],arrived[0]['monotonic_s']
    if (len(sent)!=1 or len(arrived)!=1 or rows[-1]!=arrived[0] or arrived[0].get('ok') is not True
            or not sent[0].get('request_id') or sent[0].get('request_id')!=arrived[0].get('request_id')
            or not 0<=sent[0]['monotonic_s']<=arrived[0]['monotonic_s']):
        raise RuntimeError('TRANSFER_SEGMENT_RECEIPT_INVALID: '+str(path))
    return sent[0]['monotonic_s'],arrived[0]['monotonic_s']


def bind_sequence(manifest, body, root):
    values=body.get('sequence_body_poses')
    if values is None:return
    if body.get('sequence_scope')!='DRYER_B_V1' or body.get('control_mode')!='JAKA_MOVEL' or body.get('arm')!='right':
        raise ValueError('DRYER_SEQUENCE_SCOPE_REQUIRED')
    if body.get('frame')!='BODY' or body.get('translation_unit')!='m' or body.get('rotation_unit')!='rad':
        raise ValueError('DRYER_SEQUENCE_UNITS_REQUIRED')
    if not isinstance(values,list) or not 2<=len(values)<=5:raise ValueError('SEQUENCE_LENGTH')
    for row in values:
        if not isinstance(row,list) or len(row)!=6 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in row):
            raise ValueError('INVALID_SEQUENCE_POSE')
    if max(abs(a-b) for a,b in zip(values[0],manifest['target_body_m_rad']))>1e-10:raise ValueError('SEQUENCE_FIRST_TARGET_CHANGED')
    manifest['sequence_body_poses']=values
    manifest['sequence_scope']='DRYER_B_V1'
    grippers=body.get('sequence_grippers',[])
    if grippers not in ([],[{'before_segment':0,'position_raw':400},{'before_segment':2,'position_raw':0}],[{'before_segment':2,'position_raw':400}],[{'before_segment':3,'position_raw':400}]):
        raise ValueError('INVALID_SEQUENCE_GRIPPERS')
    if grippers and ((len(grippers)==2 and len(values)!=2) or (len(grippers)==1 and (len(values) not in (4,5) or grippers[0]['before_segment']!=len(values)-2))):
        raise ValueError('SEQUENCE_GRIPPER_ORDER')
    manifest['sequence_grippers']=grippers
    if grippers:
        for name in ('config/tray_to_groove_v2.json','src/ares_r/adapters/serial_gripper.py'):
            path=Path(root)/name;manifest['files'][str(path)]=sha(path)
    manifest['sequence_speed_mm_s']=float(body.get('linear_speed_mm_s',20))
    if 'transfer_owner' in body:
        if 'c0_carry' in body:
            from .c0_carry import bind
            bind(manifest,body,root)
        else:
            bind_transfer(manifest,body,root)
    elif 'c0_carry' in body:
        raise ValueError('C0_OWNER_REQUIRED')
    # Additive opt-in binds all code/binaries used by the new execution path.
    for name in ('native/jaka_motion_session','src/ares_r/motion/jaka_session.py','src/ares_r/motion/stage_motion.py','src/ares_r/motion/manual_pose_sequence.py'):
        path=Path(root)/name;manifest['files'][str(path)]=sha(path)


def gripper_stage(provider, operation, output):
    """Single serial command under canonical owner; timed, fresh position readback."""
    from ares_r.adapters.serial_gripper import SerialGripper
    target=operation['position_raw'];device=SerialGripper('right',provider.config['grippers']['right'])
    record=dict(target_raw=target,state='START',started_monotonic_s=time.monotonic(),reads=[])
    def save():output.write_text(json.dumps(record,indent=2))
    def guard():
        if provider.stop.exists():raise RuntimeError('STOP_REQUESTED')
    def pause(seconds):
        end=time.monotonic()+seconds
        while time.monotonic()<end:guard();time.sleep(min(.05,max(0,end-time.monotonic())))
    guard();save();provider.invalidate_scene('DRYER_SEQUENCE_GRIPPER')
    try:
        guard();record['motion_sent']='UNKNOWN';save()
        device.move_to(target);record['motion_sent']=True
        # Minimum 0.5 seconds after the command; no second fixed 0.75s wait.
        pause(.5);deadline=time.monotonic()+2.0
        cfg=json.loads((Path(provider.root)/'config/tray_to_groove_v2.json').read_text())['grasp_verification']
        while True:
            guard();actual=float(device.position())
            if not math.isfinite(actual):raise ValueError('GRIPPER_NONFINITE_READBACK')
            record['reads'].append(dict(actual_raw=actual,monotonic_s=time.monotonic()));save()
            if target==400 and abs(actual-target)<=20:break
            if target==0 and len(record['reads'])>=4:
                window=[r['actual_raw'] for r in record['reads'][-4:]]
                if max(window)-min(window)<=cfg['maximum_readback_spread_raw']:
                    if min(window)<=cfg['minimum_hold_above_closed_raw'] or max(window)>=380:
                        raise RuntimeError('GRASP_NOT_CONFIRMED: '+str(window))
                    break
            if time.monotonic()>=deadline:raise RuntimeError('GRIPPER_SETTLE_TIMEOUT')
            pause(.1)
        record.update(state='PASS',completed_monotonic_s=time.monotonic());save()
    except BaseException as error:
        record.update(state='FAILED',error=str(error),completed_monotonic_s=time.monotonic());save();raise


def execute_sequence(provider,manifest,out):
    if manifest.get('sequence_scope')!='DRYER_B_V1':raise ValueError('SEQUENCE_SCOPE_CHANGED')
    root=provider.root if hasattr(provider,'root') else Path(__file__).resolve().parents[3]
    root=Path(root);out=Path(out);stop=provider.stop;owner=out.parent.name
    def guard():
        if stop.exists():raise RuntimeError('STOP_REQUESTED')
    transfer=manifest.get('transfer_owner')
    carry = manifest.get('c0_carry')=='RC3'
    if carry:
        from . import c0_carry
        c0_carry.guard(root,transfer)
    envelope='legacy'
    if transfer:
        from .cartesian_speed import CartesianSpeed
        from .tcp_profile import load_site_tcp
        check_owner(root,transfer)
        profile=CartesianSpeed(**(manifest['block_segment_profiles']['0'] if carry else manifest['empty_profile'])).validate()
        envelope=profile.speed_envelope_id
        tool=load_site_tcp(root).right
    returning='release_start_body' in manifest
    arrivals=[];dispatches=[]
    options={}
    if transfer and transfer['block'] in ('RD1F0','RD1P0'):
        from . import d1_joint_policy as joint
        proof=joint.check_transfer(root,transfer,manifest)
        if manifest.get('d1_joint_policy') != joint.REVISION:
            raise ValueError('DMP_V2_D1_LIMIT_REVISION')
        for path in (proof,Path(joint.__file__),root/joint.CONFIG):
            if manifest['files'].get(str(path))!=sha(path):
                raise ValueError('DMP_V2_D1_LIMIT_EVIDENCE_CHANGED')
        options['d1_owner']=transfer
    with JakaMotionSession(root,'right',owner_token=owner,stop_file=stop,output=out/'session',allow_execute=True,speed_envelope_id=envelope,**options) as session:
        provider.children=[session.process]
        driver=JakaMoveLDriver(root,snapshot=session.snapshot,guard=guard,invalidate=provider.invalidate_scene,stop_file=stop,owner_token=owner,session=session)
        motion=StageMotion({'JAKA_MOVEL':driver})
        if returning:
            verify_release_start(root,session,manifest['release_start_body'])
        operations={v['before_segment']:v for v in manifest.get('sequence_grippers',[])}
        for i,pose in enumerate(manifest['sequence_body_poses']):
            guard()
            if transfer:check_owner(root,transfer)
            if carry:
                c0_carry.before_leg(root,provider,manifest,session,i)
            if i in operations:gripper_stage(provider,operations[i],out/f'gripper-before-{i}.json')
            segment=MotionSegment(stage='sequence_'+str(i+1),arm='right',target_body=transform_xyz_rpy(pose[:3],pose[3:]),backend=MotionBackend.JAKA_MOVEL,linear_speed_mm_s=manifest['sequence_speed_mm_s'],linear_acceleration_mm_s2=100,orientation_speed_rad_s=.2,orientation_acceleration_rad_s2=.2,speed_envelope_id=envelope)
            if transfer and not carry and i==manifest['empty_segment']:
                segment=profile.apply(segment)
            elif transfer and str(i) in manifest.get('block_segment_profiles',{}):
                selected=CartesianSpeed(**manifest['block_segment_profiles'][str(i)]).validate()
                segment=selected.apply(segment)
            prepared=motion.prepare(segment,out/f'segment-{i+1}-prepare')
            if transfer:
                check_owner(root,transfer)
                tool.require(prepared['manifest'])
                if carry or (i==manifest['empty_segment'] and i>0):
                    epoch=root/'worklog/runtime/manual-control-epoch'
                    if manifest.get('control_epoch','')!=(epoch.read_text() if epoch.exists() else ''):
                        raise RuntimeError('POWER_CHANGED_REPREPARE')
                    for filename,digest in manifest['files'].items():
                        if sha(filename)!=digest:
                            raise RuntimeError('TRANSFER_BINDING_CHANGED: '+filename)
            if carry:
                c0_carry.guard(root,transfer)
            proof=motion.execute(segment,prepared,out/f'segment-{i+1}-execute')
            sent,arrived=dispatch_times(out/f'segment-{i+1}-execute/movel-native.jsonl',bool(transfer))
            dispatches.append(sent)
            arrivals.append(arrived)
            if carry:
                c0_carry.confirm(root,manifest,out,i,segment,proof,session)
            if returning:
                require_scale_pose(segment.target_body,proof['actual_body'],'RETREAT' if i==0 else 'LOWER_CENTER')
                if i==0:
                    tmp=out/'retreat-confirmed.tmp'
                    tmp.write_text(json.dumps(proof))
                    tmp.replace(out/'retreat-confirmed.json')
        if transfer:check_owner(root,transfer)
        terminal_index=len(manifest['sequence_body_poses'])
        if terminal_index in operations:gripper_stage(provider,operations[terminal_index],out/f'gripper-before-{terminal_index}.json')
    (out/'sequence-timing.json').write_text(json.dumps(dict(dispatches=dispatches,arrivals=arrivals,gaps_s=[dispatches[i]-arrivals[i-1] for i in range(1,len(arrivals))]),indent=2))
