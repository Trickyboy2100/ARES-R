"""ROS slot speeds. A sealed, per-job policy, separate from manual control."""
from dataclasses import replace
from pathlib import Path
import hashlib
import json
import math
import re
import time


SNAPSHOT = 'block-speed.json'
DUAL = {'RAWU0-08', 'RAWU0-09'}
RESET = {'RAWU0-06', 'RAWU0-07'}
OFFLINE = {'RU0F0-02', 'RV0F0', 'RV0P0', 'RW0P0'}
UNBOUND = {'RD2F0','RD2P0'}
SCALE = {'RA0F0','RA0P0','RC0F0','RC0P0'}
DRYER = {f'RB{(i-1)%3+1}{action}{i}' for i in range(1,7) for action in 'FP'}
PICK_PLACE = SCALE | DRYER | {'RU0F0'}
ACTIVE = PICK_PLACE | RESET | {'RD1F0','RD1P0'}
ALL = ACTIVE | DUAL | OFFLINE | UNBOUND

FIELDS = ('linear_speed_mm_s','linear_acceleration_mm_s2',
          'orientation_speed_rad_s','orientation_acceleration_rad_s2')
KEYS = ('mm_s','mm_s2','rad_s','rad_s2')
class ConfigError(ValueError):
    pass

def unique(items):
    result={}
    for k,v in items:
        if k in result:
            raise ConfigError('BLOCK_SPEED_DUPLICATE: '+k)
        result[k]=v
    return result

# Policy names describe request units, never controller override percentages.
CONFIG = Path("ros1/config/block_speeds_v2.json")
JOINT = ('joint_rad_s','joint_rad_s2')
def cart(v,a=100,w=.2,alpha=.2):
    return dict(zip(KEYS,(v,a,w,alpha)))

PRESETS = dict(transit=cart(200,200,.4,.8), dryer_empty=cart(100,100,.4,.8),
               carry=cart(100), contact=cart(100), fine=cart(40), seat=cart(30),
               transfer=dict(cart(150),joint_rad_s=.30,joint_rad_s2=.20),
               reset=dict(cart(100),joint_rad_s=.2,joint_rad_s2=.2),
               stream_a=dict(step_ticks=8), stream_b=dict(step_ticks=10), stream_turn=dict(step_ticks=10,rad_s=.2),
               planned=dict(joint_rad_s=.12,joint_rad_s2=.10))
# Routing binds only profile names and driver capabilities. It does not generate poses.
def routes(c):
    if c in DUAL:
        labels=(['PREPARE_POSITIONS','TRANSFER_RESTORE_POSITIONS','ROLLBACK_TO_STOW']
                if c.endswith('08') else ['RETURN_TO_PREPARATION_POSITIONS'])
        return dict.fromkeys(labels,'transfer')
    if c in RESET:return dict(reset='reset')
    if c in DRYER:
        if c[3]=='F':
            return dict(pregrasp='dryer_empty',advance='contact',lift='stream_b',
                        withdraw='stream_turn' if c[-1] in '124' else 'stream_b',loaded_return='carry')
        d=dict(align_lower='carry')
        if c[-1] in '1234':d['clearance']='carry'
        if c=='RB2P2':d['transit_to_above']='stream_turn'
        return dict(d,above='carry',descend='contact',retreat='contact',empty_return='dryer_empty')
    if c in SCALE:
        d=dict(align_lower='fine')
        if c[3]=='F':
            d.update(pregrasp='transit',advance='contact')
            if c=='RA0F0':
                return dict(d,lift='stream_a',withdraw='stream_a',loaded_return='transit')
            return dict(d,lift='fine',via='carry',loaded_return='carry')
        if c=='RC0P0':d.update(to_center='carry',via='carry',preplace='carry')
        else:d.update(to_center='transit',preplace='transit')
        return dict(d,descend='seat',retreat='fine',empty_return='transit')
    if c=='RU0F0':return dict(pregrasp='planned',advance='contact',lift='contact',loaded_return='planned')
    if c=='RD1F0':
        return dict(pregrasp='fine',advance='fine',lift='stream_b',withdraw='stream_turn',loaded_return='carry')
    if c=='RD1P0':
        return dict(clearance='fine',preplace='fine',descend='seat',retreat='fine',lower='carry')
    if c in UNBOUND|OFFLINE:
        # Reservations only. An unimplemented action does not acquire a motion route.
        if c[3]=='F':return dict(pregrasp='carry',advance='contact',lift='fine',loaded_return='carry')
        return dict(preplace='carry',descend='seat',retreat='fine',empty_return='carry')
    raise ConfigError('BLOCK_SPEED_UNKNOWN: '+str(c))

def prefix(c):
    if c not in PICK_PLACE:return []
    stop=('pregrasp' if c[3]=='F' else 'preplace' if c in SCALE else
          'clearance' if c[-1] in '1234' else 'above')
    path=list(routes(c))
    return path[:path.index(stop)+1]

def limits(code,stage):
    p=routes(code)[stage]
    if p=='stream_turn':return dict(step_ticks=16,rad_s=.2)
    if p=='transfer':return dict(cart(250,200),joint_rad_s=.4,joint_rad_s2=.2)
    if p in ('stream_a','stream_b'):return dict(step_ticks=16)
    if p in ('transit','dryer_empty') and not stage=='loaded_return':
        return cart(500 if p=='transit' else 100,1000,1,3)
    if code in DRYER and stage=='loaded_return':return cart(100,100)
    return PRESETS[p].copy()

def validate_row(label,row,caps,minimum_ticks=1):
    if type(row)!=dict or set(row)!=set(caps):
        raise ConfigError('BLOCK_SPEED_FIELDS: '+label+' '+str(list(caps)))
    for k,upper in caps.items():
        x=row[k]
        low=minimum_ticks if k=='step_ticks' else .001 if 'rad' in k else 1
        if 'step_ticks' in caps and k=='rad_s':low=.10
        if (type(x) not in (int,float) or (k=='step_ticks' and type(x)!=int)
                or not low<=x<=upper or not math.isfinite(x)):
            raise ConfigError(f'BLOCK_SPEED_RANGE: {label}.{k} [{low}, {upper}]')

def validate_settings(code,settings):
    if type(settings)!=dict or set(settings)!=set(routes(code)):
        raise ConfigError('BLOCK_SPEED_STAGES: '+code)
    for name,p in routes(code).items():
        validate_row(code+'.'+name,settings[name],limits(code,name),PRESETS[p].get('step_ticks',1))

def resolve(doc,code):
    result={}
    mapping=routes(code)
    local=doc['overrides'].get(code,{})
    if type(local)!=dict or not set(local)<=set(mapping):
        raise ConfigError('BLOCK_SPEED_UNKNOWN_STAGE: '+code)
    for name,p in mapping.items():
        override=local.get(name,{})
        if type(override)!=dict:raise ConfigError('BLOCK_SPEED_OVERRIDE: '+code+'.'+name)
        values=doc['defaults'][p].copy()
        values.update(override)
        result[name]=values
    validate_settings(code,result)
    return result

def validate_document(doc):
    if (type(doc)!=dict or set(doc)!={'schema','defaults','overrides'} or
        type(doc['schema'])!=int or doc['schema']!=2 or type(doc['defaults'])!=dict or
        set(doc['defaults'])!=set(PRESETS) or type(doc['overrides'])!=dict or
        not set(doc['overrides'])<=ALL):
        raise ConfigError('BLOCK_SPEED_SCHEMA')
    for p,values in doc['defaults'].items():
        if type(values)!=dict or set(values)!=set(PRESETS[p]):
            raise ConfigError('BLOCK_SPEED_DEFAULT_KEYS: '+p)
    for c in sorted(ALL):
        resolve(doc,c)
        # A local override cannot mask a bad class default.
        validate_settings(c,{k:doc['defaults'][p] for k,p in routes(c).items()})

def sequence_names(code):
    if code=='RD1P0':return list(routes(code))
    if code[3]=='F':return ['pregrasp','advance']
    if code in SCALE:return ['retreat','empty_return']
    return (['clearance'] if code[-1] in '134' else [])+['above','descend','retreat','empty_return']

def sequence(site,manifest,profile):
    owner=manifest['transfer_owner']
    c=owner['block']
    if c not in SCALE|DRYER|{'RD1F0','RD1P0'}:return
    doc,files=bound(site,owner['run'],c)
    if doc['pre']:raise ConfigError('BLOCK_SPEED_PRE_SEQUENCE_FORBIDDEN')
    names=sequence_names(c)
    if len(names)!=len(manifest['sequence_body_poses']):raise ConfigError('BLOCK_SPEED_ROUTE_CHANGED')
    if c in DRYER|{'RD1F0','RD1P0'} and any(doc['settings'][n]['mm_s']>manifest['sequence_speed_mm_s'] for n in names):
        raise ConfigError('DRYER_SLOT_SPEED_LOWER_THAN_PROFILE')
    manifest.update(block_speed_sha256=doc['sha256'],block_speed_stages=names,block_segment_profiles={})
    manifest['files'].update(files)
    for i,name in enumerate(names):
        applied=vars(tune(profile,doc['settings'],name,site)).copy()
        if i==manifest['empty_segment']:manifest['empty_profile']=applied
        else:manifest['block_segment_profiles'][str(i)]=applied

def mode_values(row):
    return {'MoveL':(row['mm_s'],row['mm_s2']),'MoveJ':tuple(row[k] for k in JOINT)}

def orientation(row):
    return [row['rad_s'],row['rad_s2']]

def check_site(site,code,settings):
    if code=='RD1P0':
        caps=dict(clearance=40,preplace=40,descend=30,retreat=40,lower=100)
        if any(settings[k]['mm_s']>v for k,v in caps.items()):
            raise ConfigError('DMP_V2_PLACE_SPEED_LIMIT')
    if code=='RD1F0':
        # The pinned native withdraw program has fixed timing; reject incompatible changes.
        fixed=dict(lift=dict(step_ticks=10),withdraw=dict(step_ticks=10,rad_s=.2),loaded_return=cart(100))
        if any(settings[k]!=v for k,v in fixed.items()):
            raise ConfigError('DMP_V2_NATIVE_SPEED_MISMATCH')
        if any(settings[k]['mm_s']>40 for k in ('pregrasp','advance')):
            raise ConfigError('DMP_V2_TRIAL_SPEED_LIMIT')
    if code in DRYER:
        family='b2' if code[-1]=='2' else 'b'
        source=Path(site)/'experiments'/(family+'-tcp15-1214')/'slot_parameters.json'
        cap=json.loads(source.read_text())['movel_speed_mm_s']
        if type(cap) not in (int,float) or not 0<cap<=100 or any(v.get('mm_s',0)>cap for v in settings.values()):
            raise ConfigError('DRYER_SLOT_SPEED_LOWER_THAN_PROFILE: '+code)

def sidecar(c,settings):
    reverse=c=='RB2P2'
    lower=settings['clearance' if reverse else 'loaded_return']
    retreat=settings['transit_to_above' if reverse else 'withdraw']
    values=[settings.get('lift',retreat)['step_ticks'],retreat['step_ticks'],retreat.get('rad_s',.2),*(lower[k] for k in KEYS)]
    return 'BLOCK_SPEED_V2 '+' '.join(map(str,values))+'\n'

def native_binary(site,name):
    folder=Path(site)/'ros/current/robot-runtime/native'
    binary=folder/name
    expected=json.loads((folder/'speed-v2-native.json').read_text())[name]
    if binary.is_symlink() or hashlib.sha256(binary.read_bytes()).hexdigest()!=expected:
        raise ConfigError('BLOCK_SPEED_NATIVE_CHANGED: '+name)
    return binary


def direct_name(c,pre,body,folder,method):
    if 'a0_transit' in body:
        stage=body['a0_transit']
        return 'to_center' if stage=='to_center_preplace' else stage
    if c in RESET:return 'reset'
    if method=='saved_pose_prepare':
        if body['pose_id']=='right/center':return 'to_center'
        return 'align_lower' if body.get('entry_alignment') else 'loaded_return'
    if c=='RU0F0':
        if body['control_mode']=='CUROBO_SERVOJ':
            return 'loaded_return' if 'u0_grasp_quat_xyzw' in body else 'pregrasp'
        return 'lift' if (folder/'native-run/lift-target.json').exists() else 'advance'
    if c in DRYER and c[3]=='P':
        if 'native_velocity_rad_s' not in body:return 'align_lower'
        return 'clearance' if c[-1] in '1234' else 'above'
    if pre and c[3]=='F':return 'pregrasp'
    if c in ('RC0F0','RC0P0'):return body['speed_leg']
    raise ConfigError('BLOCK_SPEED_UNKNOWN_DIRECT: '+c)

def adjust(c,pre,settings,method,body,folder):
    if c not in ACTIVE or 'sequence_body_poses' in body:return body
    name=direct_name(c,pre,body,folder,method)
    if pre and name not in prefix(c):raise ConfigError('BLOCK_SPEED_PRE_STAGE: '+name)
    row=settings[name]
    data=dict(body)
    data.pop('speed_leg',None)
    data.pop('entry_alignment',None)
    mode=data['control_mode']
    if mode=='CUROBO_SERVOJ':
        data.update(native_velocity_rad_s=row['joint_rad_s'],native_acceleration_rad_s2=row['joint_rad_s2'])
    elif mode=='JAKA_MOVEJ':
        data.update(joint_speed_rad_s=row['joint_rad_s'])
    elif mode=='JAKA_MOVEL':
        data.update(linear_speed_mm_s=row['mm_s'])
    else:raise ConfigError('BLOCK_SPEED_DRIVER: '+mode)
    ref=dict(run=folder.name,block=c,name=name,mode=mode,pre=pre,
             snapshot=hashlib.sha256((folder/SNAPSHOT).read_bytes()).hexdigest())
    if method=='saved_pose_prepare':
        # The saved-position adapter rebuilds the request. Bind its exact pose id
        # and mode under the private run folder, independent of global state.
        ref['pose_id']=data['pose_id']
        t=folder/'saved-speed.tmp'
        t.write_text(json.dumps(ref))
        t.replace(folder/'saved-speed.json')
    else:data['block_speed_v2']=ref
    return data

def direct(root,body):
    from .manual_pose_sequence import check_owner
    ref=body.get('block_speed_v2')
    if not ref and not (body.get('slot_ros_owner') and body.get('saved_pose_binding') and
                        not body.get('a0_transit') and body['control_mode']!='CUROBO_SERVOJ'):
        return None
    if (body.get('slot_ros_owner') is not True or not body.get('demo_console_token')
            or body['arm']!='right' or body['frame']!='BODY' or
            any(k in body for k in ('sequence_body_poses','jog','joint_preset','saved_pose_speed_profile'))):
        raise ConfigError('BLOCK_SPEED_SCOPE')
    job=json.loads((root/'worklog/runtime/demo-console/job.json').read_text())
    owner=dict(run=job['run_id'],block=job['demo_id'])
    check_owner(root,owner)
    c=owner['block']
    folder=root/'worklog/evidence/demo-console'/owner['run']
    if not ref:
        if c not in RESET|{'RC0F0','RC0P0'}:return None
        ref=json.loads((folder/'saved-speed.json').read_text())
        if ref['pose_id']!=body['saved_pose_binding']['pose_id']:raise ConfigError('BLOCK_SPEED_SAVED_POSE')
    item,files=bound(root,owner['run'],c)
    name=ref['name']
    if (any(ref[k]!=v for k,v in owner.items()) or ref['mode']!=body['control_mode'] or
            files[str(folder/SNAPSHOT)]!=ref['snapshot'] or ref['pre']!=item['pre'] or
            (job.get('execution_mode')=='PRE_V1')!=ref['pre'] or
            (ref['pre'] and name not in prefix(c))):
        raise ConfigError('BLOCK_SPEED_BINDING')
    row=item['settings'][name]
    mode=body['control_mode']
    if mode=='CUROBO_SERVOJ':
        if c!='RU0F0' or (body['native_velocity_rad_s'],body['native_acceleration_rad_s2'])!=tuple(row[k] for k in JOINT):
            raise ConfigError('BLOCK_SPEED_SERVO')
    elif mode=='JAKA_MOVEJ':
        if c not in RESET or body['joint_speed_rad_s']!=row['joint_rad_s']:raise ConfigError('BLOCK_SPEED_MOVEJ')
    elif mode!='JAKA_MOVEL' or body['linear_speed_mm_s']!=row['mm_s']:
        raise ConfigError('BLOCK_SPEED_MOVEL')
    session=ref['pre'] and c in SCALE|DRYER and name=='pregrasp'
    if session:
        import numpy as np
        from .tcp_profile import xyz_rpy_matrix
        from .cartesian_speed import TRANSIT
        tune(TRANSIT,item['settings'],name,root)
        target=folder/'native-run/approach-target.json'
        proof=json.loads(target.read_text())
        if (proof['block']!=c or proof['mode']!='PRE_V1' or proof['frame']!='BODY' or
            not np.allclose(xyz_rpy_matrix(body['pose']),proof['target_m'],atol=1e-8,rtol=0)):
            raise ConfigError('BLOCK_SPEED_APPROACH_CHANGED')
        for f in (target,root/'native/jaka_motion_session',root/'config/motion_speed_envelopes.json'):
            files[str(f)]=hashlib.sha256(f.read_bytes()).hexdigest()
    return dict(ref=ref,files=files,settings=row,session=session)

def approach_session(root,folder,provider,ref,path,execute):
    from .a0_transit import session
    from .manual_pose_sequence import check_owner
    with session(root,folder,provider,execute) as robot:
        check_owner(root,ref)
        if provider.stop.exists():raise RuntimeError('STOP_REQUESTED')
        if not execute:
            reply=robot.request('PREPARE',path,timeout=20)
            if reply.get('event')!='prepared' or reply.get('motion_sent') is not False:
                raise RuntimeError('BLOCK_SPEED_APPROACH_PREPARE')
            return reply['goal_joints_rad']
        provider.children=[robot.process]
        provider.invalidate_scene('MANUAL_JAKA_START')
        with (folder/'native.jsonl').open('x') as stream:
            reply=robot.request('EXECUTE',str(path),timeout=185,stream=stream)
        if reply.get('event')!='arrival' or reply.get('ok') is not True:
            raise RuntimeError('BLOCK_SPEED_APPROACH_ARRIVAL')


def read(site):
    path=Path(site)/CONFIG
    try:
        if path.is_symlink() or not path.is_file():
            raise ConfigError('BLOCK_SPEED_FILE_REQUIRED: '+str(path))
        raw=path.read_bytes()
        doc=json.loads(raw,object_pairs_hook=unique)
    except (OSError, UnicodeError, json.JSONDecodeError,RecursionError) as e:
        raise ConfigError('BLOCK_SPEED_INVALID: '+str(e)) from e
    validate_document(doc)
    return doc, hashlib.sha256(raw).hexdigest()

def begin(site,folder,code,pre):
    """Called in a fresh authorized worker before any gripper or motion action."""
    folder=Path(folder)
    if code in OFFLINE|UNBOUND:
        raise ConfigError('BLOCK_SPEED_NO_EXECUTOR: '+code)
    if pre and code not in PICK_PLACE:
        raise ConfigError('BLOCK_SPEED_PRE_UNSUPPORTED')
    try:
        doc,digest=read(site)
        settings=resolve(doc,code)
        check_site(site,code,settings)
        item=dict(schema=2,run=folder.name,block=code,pre=pre,sha256=digest,settings=settings)
        with (folder/SNAPSHOT).open('x') as out:
            json.dump(item,out,sort_keys=True,allow_nan=False)
        if not pre and (code=='RA0F0' or code in DRYER and (code[3]=='F' or code=='RB2P2')):
            with (folder/'native-speed.txt').open('x') as out:
                out.write(sidecar(code,settings))
        return settings
    except (ConfigError,OSError) as exc:
        # Fail before any motion. Preserve a reason for slot diagnostics.
        native=folder/'native-run'
        native.mkdir(exist_ok=True)
        try:
            with (native/'result.json').open('x') as out:
                json.dump(dict(success=False,state='FAILED',stage='SPEED_PREFLIGHT',
                               motion_dispatched=False,error=str(exc)),out)
        except FileExistsError:
            pass
        raise

def bound(site,run,code):
    if not isinstance(run,str) or not re.fullmatch('[a-f0-9]{32}',run):
        raise ConfigError('BLOCK_SPEED_RUN_INVALID')
    path=Path(site)/'worklog/evidence/demo-console'/run/SNAPSHOT
    if path.is_symlink():
        raise ConfigError('BLOCK_SPEED_SNAPSHOT_INVALID')
    if not path.is_file():raise ConfigError("BLOCK_SPEED_MISSING")
    raw=path.read_bytes()
    item=json.loads(raw,object_pairs_hook=unique)
    if (item['run']!=run or item['block']!=code or item['schema']!=2
            or type(item['pre'])!=bool or not re.fullmatch('[0-9a-f]{64}',item['sha256'])):
        raise ConfigError('BLOCK_SPEED_OWNER_CHANGED')
    validate_settings(code,item['settings'])
    return item,{str(path):hashlib.sha256(raw).hexdigest(),
                 str(Path(__file__).resolve()):hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}

def tune(profile,settings,group,site):
    values=settings.get(group,{})
    if not values:
        return profile
    if profile.speed_envelope_id!='shared_cartesian_v1':
        raise ConfigError('BLOCK_SPEED_SESSION_REQUIRED')
    limits=json.loads((Path(site)/'config/motion_speed_envelopes.json').read_text())
    envelope=limits['cartesian'][profile.speed_envelope_id]
    changes={}
    for key,attr in zip(KEYS,FIELDS):
        if key in values:
            cap=envelope['max_'+attr]
            if type(cap) not in (float,int) or not math.isfinite(cap) or values[key]>cap:
                raise ConfigError('BLOCK_SPEED_SITE_LIMIT: '+attr)
            changes[attr]=values[key]
    return replace(profile,**changes).validate()

def wrap(rpc,folder,code,pre,settings):
    """Save plan references only. Writes here are best-effort, never reissue an RPC."""
    def call(method,*args):
        if method not in ('manual_pose_prepare','saved_pose_prepare') or len(args)!=1:
            return rpc(method,*args)
        body=adjust(code,pre,settings,method,args[0],Path(folder))
        result=rpc(method,body)
        if isinstance(result,dict) and result.get('plan_id'):
            try:
                with (Path(folder)/'motion-plans.jsonl').open('a') as log:
                    row=dict(plan_id=result['plan_id'],mode=body.get('control_mode'),at=time.time(),
                             stage=body.get('block_speed_v2',{}).get('name') or body.get('a0_transit') or body.get('pose_id') or method,
                             requested_mm_s=body.get('linear_speed_mm_s'),joint_rad_s=body.get('joint_speed_rad_s'))
                    log.write(json.dumps(row,allow_nan=False)+'\n')
            except (OSError,ValueError,TypeError):
                print('BLOCK_SPEED_TRACE_WRITE_FAILED',flush=True)
        return result
    return call
