"""Install/undo D1 read reuse only, without restarting services or issuing goals."""
from pathlib import Path
import sys, fcntl, shutil, json, contextlib, hashlib

root=Path('/home/yikun/ARES-R')
dep=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'worklog/runtime/deployments/D-v21-pre-20261216-01/src'))
from site_switch import need, sha, swap, idle, call, units

backend=root/'ros/current/robot-runtime/backend'
worker=backend/'run_native.py'
helper=backend/'d1_ready.py'
script=dep/'src/d1_ready.py'
before=dep/'backup/run_native.py'
candidate=dep/'stage/run_native.py'
pin='9373a77022763270bc385ea8fe75c94441431b495759a188e8e8be8692d34667'
original='        run(source, client_type, args, row, profile, out)\n'
replacement="""        if code in ('RD1F0','RD1P0') and mode=='execute':
            from d1_ready import preparation
            with preparation(source, out):
                run(source, client_type, args, row, profile, out)
        else:
            run(source, client_type, args, row, profile, out)
"""
def catalog():
    rows=call('slot_catalog')['functions']
    need(len(rows)==29 and all(any(r['block_id']==c and r['callable'] is True
         for r in rows) for c in ('RD1F0','RD1P0')),'catalog')
    return {r['block_id']:[r.get(k) for k in ('callable','status','expected_profile_revision','epic_id')] for r in rows}

def main(mode):
    need(mode in ('stage','install','rollback'),'mode')
    need(sha(root/'experiments/dmp-tcp15-1214/dmp_actions.py')=='a3b36c70d45f63312c11a959ca23c25a7bc24c8f6a8eca398da798a31d40787d','source drift')
    if mode=='stage':
        need(sha(worker)==pin and not helper.exists() and not before.exists(),'worker changed')
        shutil.copy2(worker,before)
        need(before.read_text().count(original)==1,'invalid worker')
        candidate.write_text(before.read_text().replace(original,replacement))
        for p in (script,candidate):
            compile(p.read_bytes(),str(p),'exec')
        (dep/'manifest.json').write_text(json.dumps(dict(version='D1-ready-1',backend=str(backend.resolve()),
               source=str(script),helper=sha(script),worker=sha(candidate),backup=str(before),golden=pin,
               services=['ares-r-backend.service','ares-r-slot-blocks.service'],
               rollback='python3 -B '+__file__+' rollback'), indent=2))
    manifest=json.loads((dep/'manifest.json').read_text())
    need(sha(before)==pin and sha(candidate)==manifest['worker'] and sha(script)==manifest['helper'],'staging drift')
    prev=idle()
    old=catalog()
    print(mode,prev,len(old),units('is-active'))
    if mode=='stage': return
    with contextlib.ExitStack() as stack:
        for arm in ('right','left'):
            fd=stack.enter_context(open('/tmp/ares-r-'+arm+'-servo.lock','r'))
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        need(idle()==prev,'busy')
        if mode=='install':
            need(sha(worker)==pin and not helper.exists(),'live change')
            swap(script,helper)
            try:
                need(sha(helper)==sha(script),'helper')
                swap(candidate,worker)
                need(sha(worker)==sha(candidate) and catalog()==old and idle()==prev,'changed')
            except BaseException:
                swap(before,worker)
                raise
        else:
            need(sha(worker)==sha(candidate) and sha(helper)==sha(script),'later revision detected')
            swap(before,worker)
            need(sha(worker)==pin,'rollback')
            helper.rename(dep/'backup/d1_ready-retired.py')
    print(sha(worker),idle())

if __name__=='__main__':main(sys.argv[1])
