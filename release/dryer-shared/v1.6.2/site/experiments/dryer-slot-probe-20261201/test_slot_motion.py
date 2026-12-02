"""Offline geometry: column precedence, reverse ingress, heading and frame consistency."""
import math,sys,subprocess
import numpy as np
from scipy.spatial.transform import Rotation
from slot_motion import slot_path

g=np.eye(4);g[:3,:3]=Rotation.from_euler('xyz',[0,math.pi/2,0]).as_matrix();g[:3,3]=[.7,-.2,.9]
for yaw in [0,.03,-.04]:
    t=g.copy();t[:3,:3]=Rotation.from_euler('z',yaw).as_matrix()@t[:3,:3]
    for n in range(1,7):
        p=slot_path(n,t)
        assert np.allclose(p['above'][:3,3]-t[:3,3],[0,0,.07])
        assert np.allclose(p['pre'][:3,3]-t[:3,3],-.055*t[:3,2])
        d=p['clearance'][:3,3]-p['above'][:3,3]
        assert np.allclose(d,.1*p['back_body']+([0,-.1,0] if n in (1,4) else [0,0,0]))
        assert np.allclose(p['place_approach'][-1],t)
        assert np.allclose(p['place_approach'][-2],p['above'])
        if n in (1,4):
            f=p['clearance'][:2,2];assert np.allclose(f/np.linalg.norm(f),-d[:2]/np.linalg.norm(d[:2]))
            assert np.allclose(p['place_approach'][0],p['clearance'])
        elif n in (2,3):
            assert np.allclose(p['place_approach'][0],p['clearance'])
            assert np.allclose(p['clearance'][:3,:3],t[:3,:3])
        else:assert len(p['place_approach'])==2
print('PASS geometry: all six, BODY right=-Y, left forward heading, slot1 priority, vertical final descent, 5/6 unchanged')
# Optional helper executable tests C++ orientation math against scipy, including singularities.
if len(sys.argv)>1:
    rng=np.random.default_rng(42)
    cases=[(rng.uniform(-3,3,3),rng.normal(size=3),rng.uniform(-1,1)) for _ in range(100)]
    cases += [(np.array([.1,y,.3]),np.array([0.,0.,1.]),0.) for y in [-math.pi/2, math.pi/2]]
    for q,u,a in cases:
        u=u/np.linalg.norm(u)
        raw=subprocess.check_output([sys.argv[1],*map(str,q),*map(str,u),str(a)],text=True)
        actual=Rotation.from_euler('xyz',list(map(float,raw.split()))).as_matrix()
        expected=Rotation.from_rotvec(u*a).as_matrix()@Rotation.from_euler('xyz',q).as_matrix()
        assert np.max(np.abs(actual-expected))<1e-7
    print('PASS C++ Rodrigues/RPY vs scipy: 102 cases including gimbal lock')
