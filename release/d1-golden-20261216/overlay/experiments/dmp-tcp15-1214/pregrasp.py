"""Fresh ID3 -> shared slot offset -> pregrasp -> existing manual JAKA API."""
import argparse,json,time,urllib.request
from pathlib import Path
from ares_r.adapters.epic import EpicClient
from ares_r.manipulation.observation_transaction import detection_dict
from ares_r.perception.robot_collision import transform_xyz_rpy
from scipy.spatial.transform import Rotation

def call(method,body):
    req=urllib.request.Request('http://127.0.0.1:8766/v1/call',data=json.dumps({'method':method,'args':[body]}).encode(),headers={'Content-Type':'application/json'})
    return json.load(urllib.request.urlopen(req,timeout=60))

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--standoff-mm',type=float,required=True);ap.add_argument('--execute',action='store_true');ap.add_argument('--onsite-confirmed',action='store_true');a=ap.parse_args()
    if not 0<a.standoff_mm<=200:raise ValueError('invalid standoff')
    if a.execute and not a.onsite_confirmed:raise ValueError('onsite confirmation required')
    root=Path.cwd();out=root/'worklog/evidence/dryer-slot-pregrasp'/str(time.time_ns());out.mkdir(parents=True)
    cfg=json.loads((root/'config/system.json').read_text())
    d=detection_dict(EpicClient(cfg['epic'])._detect_profile('right_place_rightmost','place:dryer_shared_slot'))
    (out/'detection.json').write_text(json.dumps(d,indent=2))
    if not d['success']:raise RuntimeError(d['error'])
    v=d['pose']['values'];m=json.loads((root/'config/robot_world.json').read_text())['arms']['right']
    anchor=transform_xyz_rpy(m['base_xyz_m'],m['base_rpy_rad'])@transform_xyz_rpy(v[:3],v[3:])
    slot=json.loads((root/'worklog/runtime/operations/state.json').read_text())['dryer']['slots']['lower_middle']
    if slot['offset_frame']!='DETECTION':raise ValueError('expected detection-frame offset')
    o=slot['offset_m_rad'];target=anchor@transform_xyz_rpy(o[:3],o[3:])
    pre=target.copy();pre[:3,3]-=target[:3,2]*a.standoff_mm/1000
    pose=pre[:3,3].tolist()+Rotation.from_matrix(pre[:3,:3]).as_euler('xyz').tolist()
    p=call('manual_pose_prepare',dict(arm='right',pose=pose,frame='BODY',translation_unit='m',rotation_unit='rad',control_mode='JAKA_MOVEL',linear_speed_mm_s=20))
    result=dict(slot_id='lower_middle',shared_pick_place_offset=True,slot_configuration=slot,slot_body=target.tolist(),pregrasp_body_m_rad=pose,standoff_mm=a.standoff_mm,prepared=p,physical_motion=False)
    (out/'prepared.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
    if a.execute:
        r=call('manual_pose_execute',dict(plan_id=p['plan_id'],manifest_hash=p['manifest_hash'],authorization='EXECUTE MANUAL POSE',onsite_observer_confirmed=True,command_id='dryer-pregrasp-'+out.name))
        (out/'start.json').write_text(json.dumps(r,indent=2));print(json.dumps(r),flush=True)
    print(str(out),flush=True)
if __name__=='__main__':main()
