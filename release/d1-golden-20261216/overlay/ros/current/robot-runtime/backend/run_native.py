"""Canonical console child. Calls the same implementation as dryer/dmp CLI."""
import importlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from contracts import BLOCKS, resolve, runner_directory


def scope_sequence(code, out, body):
    if BLOCKS[code]['family'] in ('scale_v3','dryer','dmp_v2') and body.get('sequence_body_poses'):
        return dict(body, transfer_owner=dict(block=code,run=out.parent.name))
    return body


def main():
    code, site, mode = sys.argv[1:]
    out = Path(os.environ['ARES_DRYER_RUN_OUTPUT']) if mode=='execute' else None
    row = resolve(json.loads((out.parent/'authorization.json').read_text())) if out is not None else BLOCKS[code]
    if row.get('mode')=='PRE_V1':
        raise ValueError('PRE_ONLY_FULL_WORKER_FORBIDDEN')
    if row['ros_code'] != code:
        raise ValueError('ACTION_BLOCK_MISMATCH')
    directory = runner_directory(Path(site),row)
    sys.path.insert(0,str(directory))
    if row['family']=='dryer':
        import dryer_v2 as source
        if source.HERE!=directory.resolve():
            raise ValueError('DRYER_PARAMETERS_PATH_CHANGED')
    elif row['family']=='dmp_v2':
        from dmp_v2 import load_source, run
        source, client_type = load_source(directory, row)
    else:
        source = importlib.import_module('dmp_actions' if row['family']=='dmp' else 'dryer_actions')
    args = SimpleNamespace(slot=row.get('motion_slot', row['slot']), execute=mode=='execute', check_runtime=mode=='check')
    if mode=='check':
        source.check_native(source.native_environment())
        return
    if mode!='execute':
        raise ValueError('INVALID_WORKER_MODE')
    from ares_r.motion.block_speed import begin, wrap
    speeds = begin(site,out.parent,code,False)
    if code.startswith('RB') and (code[3]=='F' or code=='RB2P2'):
        from ares_r.motion.block_speed import native_binary
        source.NATIVE=native_binary(site,'withdraw_b_speed_v2')
        from ares_r.motion.block_speed import sidecar
        os.environ['ARES_SPEED_V2_NATIVE']=sidecar(code,speeds).strip()
    rpc = wrap(source.rpc,out.parent,code,False,speeds)
    def scoped(method,*args):
        if method=='operations_stop':
            return rpc('slot_abort_owned_motion',dict(plan_id=rpc('physical_status').get('plan_id')))
        if method=='manual_pose_prepare' and len(args)==1:
            return rpc(method,scope_sequence(code,out,args[0]))
        return rpc(method,*args)
    source.rpc = scoped
    if row['family']=='reset':
        from reset_lower_center import execute_reset
        execute_reset(Path(site),Path(os.environ['ARES_DRYER_RUN_OUTPUT']),row,source.rpc,source.wait_stable)
    elif row['family']=='u0':
        from u0_concrete_fetch import execute_fetch
        out=Path(os.environ['ARES_DRYER_RUN_OUTPUT'])
        execute_fetch(json.loads((out.parent/'u0-profile.json').read_text()),out,source)
    elif row['family']=='scale_v3':
        from scale_lower_center import DryerRuntime, run_workflow
        out.mkdir(parents=True)
        config = json.loads((out.parent/'scale-profile.json').read_text())
        try:
            runtime = DryerRuntime(source, row, config, out)
        except Exception as error:
            (out/'result.json').write_text(json.dumps(dict(success=False, state='FAILED',
                function=row['native_code'], stage='BIND_SAVED_POSES', error=str(error))))
            raise
        run_workflow(row, out, runtime)
    elif row['family']=='dmp_v2':
        profile = json.loads((out.parent/'dmp-v2-profile.json').read_text())
        run(source, client_type, args, row, profile, out)
    elif row['action']=='F':
        source.run_fetch(args)
    else:
        source.run_place(args)


if __name__=='__main__':
    main()
