"""AC0F0 release contract: the verified ID10 cycle through post-lift readback."""
import hashlib
import json
from pathlib import Path

ALIAS='function-AC0F0-v2.0'
VERSION='2.0'
AUTH='RIGHT SIFT PICK LIFT230 HOLD'
SOURCE_SHA='63298fc5037437f32eff24dc00dfd70e824e7fe9f0f26fcfc2b0b070faba7ba5'
SOURCE_RUN='2c42d1fc7a09422ab0dc656d77d359f4'
SOURCE='scripts/run_task_pick_reset_timing.py'
RESULT='SIFT_PICK_LIFT230_HOLD'

def load(path):
    return json.loads(Path(path).read_text())

def catalog_entry(root):
    from .sift_candidate_release import ready
    p=Path(root)/SOURCE
    available=ready(root) and p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==SOURCE_SHA
    return dict(alias=ALIAS,demo_id='right_arm_sift_scale_fetch_hold_v2',
        capability_code='AC0F0',capability_version=VERSION,parameters_sha256=SOURCE_SHA,
        demo_type='GOLDEN',tags=['Fetch','Golden','Delivered'],strategy='sift_fetch_hold_v2',
        delivery_native_ready=True,delivered=True,execution_ready=available,
        title='AC0F0 · 天平筛网取料并持稳 · V2.0',
        preparation='C0筛网在原槽、ID10可识别、右臂空手且在当前全局center；底盘与左臂静止、现场监督与急停可用。结束时保持夹持，不自动放回。',
        verification_note='Golden动作来自11月20日ID10/新TCP3成功完整循环的前半程；独立HOLD和ROS实机验收单独登记。',
        start_parameters=dict(empty_hand_confirmed=True))

def hold_source(source):
    if hashlib.sha256(source).hexdigest()!=SOURCE_SHA:
        raise ValueError('AC0F0_DELIVERY_SOURCE_CHANGED')
    text=source.decode()
    swaps=(
        ("AUTH='RIGHT PICK RESET TIMING'",f"AUTH={AUTH!r}"),
        ("if a.authorization!=(RETURN_AUTH if a.return_only else AUTH)",
         "if a.return_only or a.authorization!=AUTH"),
        ("    os.environ['ARES_R_ACTIVE_MANIPULATION_TASK']=task['demo_id']",
         "    if not tcp3_id10_candidate:raise ValueError('AC0F0_EXPECTS_ID10_CANDIDATE')\n"
         "    os.environ['ARES_R_ACTIVE_MANIPULATION_TASK']=task['demo_id']"),
        ("out!=prepared/('return-execution' if a.return_only else 'execution')",
         "out!=prepared/'hold-execution'"),
        ("live.stopfile=prepared/('timing-return-stop.request' if a.return_only else 'timing-stop.request')",
         "live.stopfile=prepared/'timing-hold-stop.request'"),
    )
    for old,new in swaps:
        if text.count(old)!=1:raise ValueError('AC0F0_PREFIX_CONTRACT_CHANGED')
        text=text.replace(old,new,1)
    end="        state['holding_verified']=True\n        measured('LOWER230',lambda:segment('lower230'))"
    if text.count(end)!=1:raise ValueError('AC0F0_HOLD_BOUNDARY_CHANGED')
    prefix=text.index(end)
    suffix=text.index('    except BaseException as exc:',prefix)
    text=text[:prefix]+"""        final=live.telemetry()
        state.update(state='COMPLETED',stage='HOLD_AFTER_LIFT230',holding_verified=True,
                     elapsed_s=time.monotonic()-start)
        save(out/'status.json',state)
        save(out/'result.json',dict(result='SIFT_PICK_LIFT230_HOLD',target_reached=True,
            holding_verified=True,reset_complete=False,stages=rows,final=final,
            elapsed_s=state['elapsed_s']))
        return
"""+text[suffix:]
    return text

def validate_hold(result):
    if (result.get('result')!=RESULT or result.get('target_reached') is not True
            or result.get('holding_verified') is not True or result.get('reset_complete') is not False):
        raise RuntimeError('AC0F0_HOLD_PROOF_MISSING')
    rows=result['stages']
    stages=[x['stage'] for x in rows]
    if stages[-2:]!=['LIFT230','VERIFY_AFTER_LIFT_GRIPPER_ONLY'] or set(stages)&{'LOWER230','RELEASE','RETREAT','RESET_CENTER'}:
        raise RuntimeError('AC0F0_INVALID_HOLD_STAGE_SEQUENCE')
    values={row['stage']:row['result'] for row in rows}
    for name in ('VERIFY_BEFORE_LIFT','VERIFY_AFTER_LIFT_GRIPPER_ONLY'):
        if values[name]['verification']['result']!='PASS':
            raise RuntimeError('AC0F0_GRIPPER_PROOF_MISSING')
    z=lambda phase:values[phase]['tcp_body'][2][3]
    delta=z('LIFT230')-z('CONTACT')
    if not .225<=delta<=.235:raise RuntimeError('AC0F0_LIFT_DISPLACEMENT_OUTSIDE_TOLERANCE')
    return dict(pre_lift=values['VERIFY_BEFORE_LIFT'],post_lift=values['VERIFY_AFTER_LIFT_GRIPPER_ONLY'],
                actual_lift_m=delta,final=result['final'])
