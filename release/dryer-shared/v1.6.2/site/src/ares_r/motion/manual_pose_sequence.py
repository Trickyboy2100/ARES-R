"""Opt-in B-station MoveL sequences under the canonical manual task owner."""
import json,math,time
from pathlib import Path
from .stage_motion import StageMotion, MotionSegment, MotionBackend, JakaMoveLDriver, sha
from .jaka_session import JakaMotionSession
from ..perception.robot_collision import transform_xyz_rpy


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
    with JakaMotionSession(root,'right',owner_token=owner,stop_file=stop,output=out/'session',allow_execute=True) as session:
        provider.children=[session.process]
        driver=JakaMoveLDriver(root,snapshot=session.snapshot,guard=guard,invalidate=provider.invalidate_scene,stop_file=stop,owner_token=owner,session=session)
        motion=StageMotion({'JAKA_MOVEL':driver})
        operations={v['before_segment']:v for v in manifest.get('sequence_grippers',[])}
        for i,pose in enumerate(manifest['sequence_body_poses']):
            guard()
            if i in operations:gripper_stage(provider,operations[i],out/f'gripper-before-{i}.json')
            segment=MotionSegment(stage='sequence_'+str(i+1),arm='right',target_body=transform_xyz_rpy(pose[:3],pose[3:]),backend=MotionBackend.JAKA_MOVEL,linear_speed_mm_s=manifest['sequence_speed_mm_s'],linear_acceleration_mm_s2=100,orientation_speed_rad_s=.2,orientation_acceleration_rad_s2=.2)
            prepared=motion.prepare(segment,out/f'segment-{i+1}-prepare')
            motion.execute(segment,prepared,out/f'segment-{i+1}-execute')
        terminal_index=len(manifest['sequence_body_poses'])
        if terminal_index in operations:gripper_stage(provider,operations[terminal_index],out/f'gripper-before-{terminal_index}.json')
    arrivals=[];dispatches=[]
    for i in range(len(manifest['sequence_body_poses'])):
        rows=[json.loads(line) for line in (out/f'segment-{i+1}-execute/movel-native.jsonl').read_text().splitlines() if line.startswith('{')]
        dispatches.append(next(r['monotonic_s'] for r in rows if r['event']=='dispatch'))
        arrivals.append(next(r['monotonic_s'] for r in rows if r['event']=='arrival'))
    (out/'sequence-timing.json').write_text(json.dumps(dict(dispatches=dispatches,arrivals=arrivals,gaps_s=[dispatches[i]-arrivals[i-1] for i in range(1,len(arrivals))]),indent=2))
