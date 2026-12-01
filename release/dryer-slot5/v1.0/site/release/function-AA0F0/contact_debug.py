"""Pinned AA0F0 diagnostic: stop after verified CONTACT, before CLOSE."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types

MARKER = "        measured('CLOSE',lambda:live.gripper(params['gripper_closed_raw']))"
CHECKPOINT = '''        checkpoint = dict(schema_version=1, state='AWAITING_MANUAL_ALIGNMENT',
            task_scope='AA0F0', automatic_resume=False, gripper_command_raw=params['gripper_pregrasp_raw'],
            scene_snapshot_id=request['scene_snapshot_id'],
            task_target_pose_body_m_rad=request.get('task_target_pose_body_m_rad'),
            T_link6_tcp=request.get('T_link6_tcp'), actual=live.telemetry())
        save(out/'contact-debug-checkpoint.json',checkpoint)
        state.update(state='COMPLETED',stage='AWAITING_MANUAL_ALIGNMENT',elapsed_s=time.monotonic()-start)
        save(out/'status.json',state)
        save(out/'result.json',dict(result='CONTACT_DEBUG_STOPPED_BEFORE_CLOSE',
            target_reached=True,holding_verified=False,reset_complete=False,
            elapsed_s=time.monotonic()-start,stages=rows,final=checkpoint['actual']))
        return
'''


def instrument(source):
    if source.count(MARKER) != 1:
        raise ValueError('DEBUG_CLOSE_BOUNDARY_CHANGED')
    return source.replace(MARKER, CHECKPOINT + MARKER)


def main():
    p=argparse.ArgumentParser();p.add_argument('--site',type=Path,required=True)
    p.add_argument('--prepared',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();site=a.site.resolve()
    if not os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN'):raise PermissionError('CANONICAL_OWNER_REQUIRED')
    sys.path[:0]=[str(site/'src'),str(site/'scripts'),str(site.parent/'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks')]
    from aa0f0_console import verify_profile
    library=site.parent/'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks'
    verify_profile(site,library)
    from ares_r.demos.startup_preflight import check_pick_start
    check_pick_start(site)
    manifest=json.loads((library/'patches/tray_hold_manifest.json').read_text())
    raw=(site/'scripts/run_pick_reset_timing.py').read_bytes();patch=(library/'patches/tray_hold.patch').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=manifest['source_sha256'] or hashlib.sha256(patch).hexdigest()!=manifest['patch_sha256']:
        raise ValueError('DEBUG_SOURCE_OR_PATCH_CHANGED')
    with tempfile.TemporaryDirectory(prefix='aa0f0-contact-debug-') as folder:
        target=Path(folder)/'scripts/run_pick_reset_timing.py';target.parent.mkdir();target.write_bytes(raw)
        subprocess.run(['patch','--batch','-p1'],cwd=folder,input=patch,capture_output=True,check=True)
        if hashlib.sha256(target.read_bytes()).hexdigest()!=manifest['result_sha256']:raise ValueError('DEBUG_BASE_HASH_CHANGED')
        source=instrument(target.read_text());module=types.ModuleType('aa0f0_contact_debug_candidate');module.__file__=str(target)
        exec(compile(source,str(target),'exec'),module.__dict__)
        module.ROOT=site
        sys.argv=['contact-debug','--prepared',str(a.prepared),'--output',str(a.output),
                  '--authorization',module.HOLD_AUTH,'--hold-after-lift','--onsite-observer-confirmed']
        module.main()

if __name__=='__main__':main()
