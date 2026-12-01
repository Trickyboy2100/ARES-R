"""Task-local absolute XYZ adapter for the commissioned JAKA MoveL descent."""
import ast
from pathlib import Path


def body_point_to_base_mm(position_body_m, base_origin_body_m, rotation_body_from_base):
    import numpy as np
    point=np.asarray(position_body_m,dtype=float)
    if point.shape!=(3,) or not np.isfinite(point).all():
        raise ValueError('AA0P0_V12_INVALID_ID9_XYZ')
    return np.asarray(rotation_body_from_base,dtype=float).T@((point-np.asarray(base_origin_body_m))*1000.)


def install_id9_absolute_descent(existing):
    # Keep the site's SDK operations, controller guards and 10 mm/s profile.
    # Once the repository exposes this shared script, this adapter can become
    # an optional keyword on its regular controller API.
    path=Path(existing.__file__)
    source=path.read_text()
    nodes={n.name:n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)}
    move=ast.get_source_segment(source,nodes['controller_body_move'])
    place=ast.get_source_segment(source,nodes['stage_place'])

    def replace(text,old,new):
        if text.count(old)!=1:
            raise ValueError('AA0P0_V12_NATIVE_DESCENT_SOURCE_CHANGED')
        return text.replace(old,new)

    move=replace(move,"label='descend', ik=None, seed_joints=None):",
                      "label='descend', ik=None, seed_joints=None, target_body_m=None):")
    anchor="        record.update(start_tcp_mm_rad=start_pose, target_tcp_mm_rad=target,"
    move=replace(move,anchor,"""
        if target_body_m is not None:
            absolute = np.asarray(target_body_m, dtype=float)
            desired_base_mm = aa0p0_v12_body_point_to_base_mm(
                absolute, world['arms']['right']['base_xyz_m'], rotation)
            delta_base_mm = desired_base_mm - np.asarray(start_pose[:3])
            vector = rotation @ delta_base_mm / 1000.
            travel_mm = float(np.linalg.norm(delta_base_mm))
            if not 1. <= travel_mm <= 200.:
                raise ValueError('AA0P0_V12_INVALID_ID9_TRAVEL')
            target = desired_base_mm.tolist() + start_pose[3:]
            record.update(target_body_m=absolute.tolist(),
                          requested_body_vector_m=vector.tolist(), requested_travel_mm=travel_mm)
"""+anchor)
    move=replace(move,"                if trimmed > 0:\n",
        "                if trimmed > 0 and target_body_m is not None:\n"
        "                    save(Path(out) / ('%s.direct-move.json' % label), record)\n"
        "                    raise SystemExit('AA0P0_ID9_TARGET_EXCEEDS_SOFT_LIMIT_NO_CLIPPED_DESCENT')\n"
        "                if trimmed > 0:\n")
    begin=place.index("    elif descent_mode == 'CONTROLLER_LINEAR_MOVE':\n")
    end=place.index("    else:\n        descending = plan_descend(out)",begin)
    branch=place[begin:end]
    branch=replace(branch,"                                      ik=ik_handle, seed_joints=seed)",
                       "                                      ik=ik_handle, seed_joints=seed, target_body_m=place)")
    branch=replace(branch,
        "        if (abs(delta[0]) > platform['descent_tolerance_m']\n"
        "                or abs(delta[1]) > platform['descent_tolerance_m']\n"
        "                or abs(delta[2] + descent) > platform['descent_tolerance_m']):\n"
        "            raise SystemExit('descent is not a %.0f mm BODY -Z move: %s'\n"
        "                             % (descent * 1000, np.round(delta, 4).tolist()))",
        "        error_xyz = np.asarray(before) - np.asarray(place)\n"
        "        if not np.isfinite(error_xyz).all() or np.linalg.norm(error_xyz) > platform['descent_tolerance_m']:\n"
        "            raise SystemExit('AA0P0_ID9_MOVE_L_ARRIVAL_FAILED: No release; error_mm=%s'\n"
        "                             % np.round(error_xyz * 1000, 3).tolist())")
    place=place[:begin]+branch+place[end:]
    context=existing.__dict__
    compiled=compile(move+'\n'+place,str(path)+'[AA0P0_V12_ID9_ABSOLUTE]', 'exec')
    context['aa0p0_v12_body_point_to_base_mm']=body_point_to_base_mm
    exec(compiled,context)
