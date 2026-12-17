"""Right TCP15. BODY transforms in metres, radians. No physical commands."""
from pathlib import Path
import xml.etree.ElementTree as ET
import math
import numpy as np
from scipy.spatial.transform import Rotation as R, Slerp

LEVEL = R.from_euler('xyz',[-90,0,-90],degrees=True).as_matrix()


def level(start):
    end = start.copy()
    end[:3,:3] = LEVEL
    return end


def error(a,b):
    return (float(np.linalg.norm(a[:3,3]-b[:3,3])*1000),
            float(np.degrees(R.from_matrix(a[:3,:3].T@b[:3,:3]).magnitude())))


def require_at(a,b,where):
    mm,deg=error(a,b)
    if not (mm<=1 and deg<=.5):
        raise RuntimeError(f'U0_TCP_MISMATCH {where}: {mm:.3f} mm, {deg:.3f} deg')


def check_path(start,q0,targets,solver,geometry,limits,guard):
    q=np.array(q0)
    ends=[]
    low,high=np.array(limits['lower_rad']),np.array(limits['upper_rad'])
    margin=max(float(limits.get('soft_limit_margin_rad',0)),math.radians(2))
    for label,goal in targets:
        mm,deg=error(start,goal)
        if (label=='level' and mm>1e-6) or (label in ('level','handover') and deg>65):
            raise ValueError('U0_LEVEL_GEOMETRY')
        n=max(4,math.ceil(mm/3),math.ceil(deg/.75))
        interp=Slerp([0,1],R.from_matrix([start[:3,:3],goal[:3,:3]]))
        minimum=math.inf
        ts=np.linspace(0,1,n+1)
        rotations=interp(ts).as_matrix()
        for i,t in enumerate(ts):
            if i%8==0:
                guard()
            sample=np.eye(4)
            sample[:3,:3]=rotations[i]
            sample[:3,3]=start[:3,3]+t*(goal[:3,3]-start[:3,3])
            new,actual=solver(q,sample)
            if new.shape!=(6,) or not np.isfinite(new).all():
                raise ValueError('U0_BAD_IK')
            gap=np.minimum(new-low,high-new)
            j=int(np.argmin(gap))
            minimum=min(minimum,float(gap[j]))
            if gap[j]<margin or np.max(abs(new-q))>math.radians(10):
                raise RuntimeError(f'U0_PATH_LIMIT_OR_WRAP {label} {i}/{n}: '
                                   f'J{j+1} margin={np.degrees(gap[j]):.2f} deg '
                                   f'q={np.degrees(new).round(2).tolist()}')
            require_at(actual,sample,label)
            geometry(new)
            q=new
        ends.append(q.copy())
        print(f'U0_PATH {label} samples={n+1} min_margin_deg={np.degrees(minimum):.3f}',flush=True)
        start=goal
    return ends


def robot_geometry(model,world,ignore,corrections,profile,left):
    """Compile static geometry once per fresh pair of arm reads, never across plans."""
    from ares_r.perception import robot_collision as rc
    audits={}
    for arm in ('left','right'):
        tool=profile.tool(arm)
        audits[arm]=dict(T_controller_model=corrections[arm], diagnostics=dict(
            joint_position_rad=left,tool_data=dict(tool_id=tool.slot,pose_mm_rad=tool.flange_xyz_mm_rpy_rad)))
    # Use the canonical snapshot to preserve the exact box dimensions and owner filters.
    template=rc.build_geometry_snapshot(model,world,audits)
    def arm_boxes(side):
        return [b for b in template.boxes if b.kind!='tcp_site_marker' and
                b.owner in (side+'_arm',side+'_gripper_tool')]
    fixed=arm_boxes('left')
    moving=arm_boxes('right')
    root=ET.parse(str(Path(model['asset_root'])/model['urdf'])).getroot()
    chain=[]
    for idx in range(1,7):
        joint=root.find("joint[@name='joint%d']" % idx)
        axis=[float(v) for v in joint.find('axis').get('xyz','0 0 1').split()]
        chain.append((rc._origin(joint),axis))
    mount=rc._world_arm_transform(world,'right')@np.asarray(corrections['right'])
    local=[]
    for b in moving:
        name=b.geometry_id.split('/')[-1]
        if name=='gripper':
            local.append(('link6',model['gripper_max_envelope_link6']))
        else:
            local.append((name,model['arm_link_boxes'][name]))
    names=[b.geometry_id.split('/')[-1].replace('gripper','4C2_baselink') for b in moving]
    pairs=[(i,j) for i,a in enumerate(names) for j,c in enumerate(names)
           if j>i and c not in ignore.get(a,[]) and a not in ignore.get(c,[])]
    radii=np.linalg.norm([b.half_extents_m for b in moving+fixed],axis=1)
    n=len(moving)
    bounds=(radii[:n,None]+radii[None,:]+1e-7)**2

    def check(q):
        if np.shape(q)!=(6,) or not np.isfinite(q).all():
            raise ValueError('U0_BAD_IK')
        cur=np.eye(4)
        links={'base_link':mount}
        for idx,((origin,axis),angle) in enumerate(zip(chain,q),1):
            cur=cur@origin@rc._axis_rotation(axis,float(angle))
            links['link%d'%idx]=mount@cur
        boxes=[rc._box_from_local(b.geometry_id,b.owner,b.kind,spec,links[link],b.source)
               for b,(link,spec) in zip(moving,local)]+fixed
        centers=np.asarray([b.center_body_m for b in boxes])
        if not np.isfinite(centers).all() or not np.isfinite(bounds).all():
            raise ValueError('U0_BAD_GEOMETRY')
        # Disjoint enclosing spheres imply disjoint boxes. Retain SAT for every other pair.
        delta=centers[:n,None]-centers[None,:]
        near=np.einsum('ijk,ijk->ij',delta,delta)<=bounds
        for i,j in zip(*np.nonzero(near[:,n:])):
            if rc.obb_overlap(boxes[i],boxes[n+j]):
                raise RuntimeError('U0_ARM_PAIR_OVERLAP')
        for i,j in pairs:
            if near[i,j] and rc.obb_overlap(boxes[i],boxes[j]):
                raise RuntimeError(f'U0_ARM_OVERLAP {names[i]} {names[j]}')
    return check
