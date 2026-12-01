"""Read-only shared SDK benchmark for either arm. No execute option exists."""
import argparse,json,statistics,time
from pathlib import Path
import numpy as np
from ares_r.motion.jaka_session import JakaMotionSession
from ares_r.motion.stage_motion import JakaMoveLDriver
from ares_r.motion.shared_motion import SharedMotion
from ares_r.motion.se3 import pose_mm_rad_to_matrix
from ares_r.perception.robot_collision import transform_xyz_rpy

def main():
    p=argparse.ArgumentParser();p.add_argument('--site',type=Path,required=True)
    p.add_argument('--arm',choices=['left','right'],required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();root=a.site.resolve();out=a.output.resolve();stop=out/'stop'
    with JakaMotionSession(root,a.arm,owner_token='READONLY_BENCHMARK',stop_file=stop,
            output=out/'session',allow_execute=False,speed_envelope_id='shared_cartesian_v1') as session:
        rows=[]
        for _ in range(8):
            start=time.monotonic();actual=session.snapshot(a.arm);rows.append(time.monotonic()-start);time.sleep(.05)
        world=json.loads((root/'config/robot_world.json').read_text())['arms'][a.arm]
        T=transform_xyz_rpy(world['base_xyz_m'],world['base_rpy_rad'])@np.asarray(pose_mm_rad_to_matrix(actual['tcp_mm_rad']))
        driver=JakaMoveLDriver(root,snapshot=session.snapshot,guard=lambda:None,invalidate=lambda _:None,
            stop_file=stop,owner_token=session.owner_token,session=session)
        request=dict(schema_version=1,stage='readonly_current_pose',arm=a.arm,backend='JAKA_MOVEL',frame='BODY',target_body=T.tolist(),
            cartesian=dict(speed_envelope_id='shared_cartesian_v1',linear_speed_mm_s=40,linear_acceleration_mm_s2=100,
                           orientation_speed_rad_s=.2,orientation_acceleration_rad_s2=.2))
        start=time.monotonic();SharedMotion(jaka_driver=driver).prepare(request,out/'prepare-current')
        result=dict(motion_sent=False,login_s=session.ready['login_s'],snapshot_median_s=statistics.median(rows),
            snapshot_samples_s=rows,controller_ik_prepare_s=time.monotonic()-start,actual=actual,T_body_tcp=T.tolist())
        (out/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))

if __name__=='__main__':main()
