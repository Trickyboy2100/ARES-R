import hashlib,json,os,shutil,subprocess,time
from pathlib import Path
from urllib.request import Request,urlopen
root=Path('/home/yikun/ARES-R-RC1-20261019');wall=Path('/home/yikun/ARES-R-DRYER-WALL-V1-20261202/release/dryer-wall-v1');stage=Path('/tmp/ares-dryer-wall-v162')
def rpc(method):
 with urlopen(Request('http://127.0.0.1:8766/v1/call',data=json.dumps({'method':method,'args':[]}).encode(),headers={'Content-Type':'application/json'}),timeout=15) as r:return json.load(r)
console=rpc('demo_console_status');physical=rpc('physical_status')
if console.get('running') or console.get('executing') or physical.get('state')=='RUNNING':raise RuntimeError('ACTIVE_TASK_DO_NOT_DEPLOY')
processes=subprocess.check_output(['ps','-eo','pid,args'],text=True)
for line in processes.splitlines():
 if any(x in line for x in ('dryer_slot.py --action','AB2F5.py --execute','AB2P5.py --execute','fetch5.py --execute','withdraw_flow /home/')):raise RuntimeError('EXTERNAL_DRYER_TASK_RUNNING: '+line)
manifest=json.loads((stage/'deploy-manifest.json').read_text())
for item in manifest:
 p=Path(item['destination'])
 current=hashlib.sha256(p.read_bytes()).hexdigest()
 if current!=item['before']:raise RuntimeError('SITE_CHANGED: '+str(p))
 for_test=stage/item['source']
 if hashlib.sha256(for_test.read_bytes()).hexdigest()!=item['after']:raise RuntimeError('STAGED_SOURCE_CHANGED')
backup=root/'worklog/evidence/dryer-wall-deploy'/str(time.time_ns());backup.mkdir(parents=True)
(backup/'before-status.json').write_text(json.dumps({'console':console,'physical':physical},indent=2))
(backup/'manifest.json').write_text(json.dumps(manifest,indent=2))
for i,item in enumerate(manifest):shutil.copy2(item['destination'],backup/(str(i)+'.before'))
# Stop only the idle backend; preserve WebUI, planner, ROS, controller, existing services.
subprocess.run(['systemctl','--user','stop','ares-r-backend.service'],check=True)
try:
 for item in manifest:
  dest=Path(item['destination']);temp=dest.with_name(dest.name+'.v162-new')
  shutil.copy2(stage/item['source'],temp);os.replace(temp,dest)
 subprocess.run(['systemctl','--user','start','ares-r-backend.service'],check=True)
 for _ in range(40):
  try:
   catalog=rpc('demo_console_catalog');break
  except Exception:time.sleep(.5)
 else:raise RuntimeError('DEPLOYED_BACKEND_UNAVAILABLE')
 rows=[r for r in catalog['demos'] if r.get('strategy')=='dryer_shared_native']
 assert len(rows)==12 and all(r['capability_version']=='1.6.2' and r['execution_ready'] for r in rows)
 status=rpc('demo_console_status');assert not status.get('executing')
 (backup/'after-catalog.json').write_text(json.dumps(catalog,indent=2,ensure_ascii=False))
 (backup/'after-status.json').write_text(json.dumps(status,indent=2,ensure_ascii=False))
 print(json.dumps({'backup':str(backup),'native_cards':len(rows),'executing':status.get('executing'),'motion_sent':False}))
except BaseException:
 subprocess.run(['systemctl','--user','stop','ares-r-backend.service'],check=True)
 for i,item in enumerate(manifest):shutil.copy2(backup/(str(i)+'.before'),item['destination'])
 subprocess.run(['systemctl','--user','start','ares-r-backend.service'],check=True)
 raise
