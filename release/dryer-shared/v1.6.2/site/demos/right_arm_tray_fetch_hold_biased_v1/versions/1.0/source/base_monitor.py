"""B-only independent AMR reader; original freshness/motion gates retained."""
import json,os,subprocess,sys,time,uuid
from pathlib import Path
from collections import deque
from urllib.request import urlopen

class BaseMonitor:
 def __init__(self,read_sample,**kwargs):
  self.root=Path(__file__).resolve().parents[2];self.path=self.root/'worklog/runtime'/('B-base-'+uuid.uuid4().hex+'.json');self.proc=None
 def start(self):
  url=json.loads((self.root/'config/system.json').read_text())['base']['base_url'].rstrip('/')+'/robot/status'
  self.proc=subprocess.Popen([sys.executable,__file__,'--reader',url,str(self.path)],env=os.environ,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);return self
 def snapshot(self,*,allow_stale=False):
  from ares_r.manipulation.pick_reset_pipeline import stationary_window
  if self.proc.poll() is not None:raise RuntimeError('BASE_READER_EXITED')
  try:data=json.loads(self.path.read_text())
  except (OSError,ValueError):raise RuntimeError('BASE_WINDOW_WARMING')
  if data.get('error'):raise RuntimeError('base monitor failed: '+data['error'])
  if allow_stale:raise ValueError('B_STALE_FEEDBACK_NOT_ALLOWED')
  return stationary_window(data['rows'],time.monotonic())
 def wait_ready(self,check_cancelled=lambda:None,timeout_s=8):
  deadline=time.monotonic()+timeout_s
  while True:
   check_cancelled()
   try:return self.snapshot()
   except RuntimeError as e:
    if str(e) not in ('BASE_WINDOW_WARMING','BASE_WINDOW_STALE') or time.monotonic()>deadline:raise
   time.sleep(.02)
 def close(self):
  if self.proc is not None and self.proc.poll() is None:
   self.proc.terminate()
   try:self.proc.wait(timeout=3)
   except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=2)

def reader(url,path):
 from ares_r.manipulation.pick_reset_pipeline import stationary_window
 rows=deque(maxlen=64)
 def save(data):
  tmp=Path(str(path)+'.tmp');tmp.write_text(json.dumps(data));tmp.replace(path)
 try:
  while True:
   with urlopen(url,timeout=5) as stream:d=json.load(stream)
   row=dict(state=d['state']['current']['state'],map_id=d['info']['mapId'],motion_log_id=d.get('log',{}).get('id'),motion_queue_id=d.get('log',{}).get('queueId'),at_monotonic=time.monotonic())
   rows.append(row)
   while len(rows)>3 and rows[1]['at_monotonic']<=row['at_monotonic']-2:rows.popleft()
   try:stationary_window(rows,time.monotonic())
   except RuntimeError as e:
    if str(e)!='BASE_WINDOW_WARMING':raise
   save(dict(rows=list(rows),error=None));time.sleep(.2)
 except BaseException as e:save(dict(rows=list(rows),error=str(e)));raise
if __name__=='__main__':
 if len(sys.argv)!=4 or sys.argv[1]!='--reader':raise SystemExit('reader arguments required')
 reader(sys.argv[2],Path(sys.argv[3]))
