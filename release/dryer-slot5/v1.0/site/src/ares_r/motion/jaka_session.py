"""One task / one arm / one serial native SDK owner, without motion redispatch."""
import hashlib
import json
import math
import os
from pathlib import Path
import selectors
import signal
import subprocess
import threading
import time
import uuid


class JakaMotionSession:
    def __init__(self,root,arm,*,owner_token,stop_file,output,allow_execute=False,binary=None,speed_envelope_id='legacy'):
        if arm not in ('left','right') or not owner_token:raise ValueError('ARM_AND_OWNER_REQUIRED')
        self.root=Path(root).resolve();self.arm=arm;self.owner_token=owner_token
        self.stop_file=Path(stop_file).resolve();self.output=Path(output).resolve()
        if self.root/'worklog/evidence' not in self.output.parents:raise ValueError('SITE_EVIDENCE_REQUIRED')
        self.output.mkdir(parents=True,exist_ok=False)
        self.session_id=uuid.uuid4().hex;self.binary=Path(binary or self.root/'native/jaka_motion_session').resolve()
        self.ip=json.loads((self.root/'config/system.json').read_text())['jaka']['arms'][arm]['ip']
        if self.ip!=dict(left='192.168.99.100',right='192.168.99.101')[arm]:raise ValueError('CONTROLLER_ARM_IDENTITY_MISMATCH')
        limits=json.loads((self.root/'config/jaka_mini2_motion.site.json').read_text());margin=limits.get('soft_limit_margin_rad',0)
        lower=[v+margin for v in limits['lower_rad']];upper=[v-margin for v in limits['upper_rad']]
        self.speed_envelope_id=speed_envelope_id
        self.speed_fields=('linear_speed_mm_s','linear_acceleration_mm_s2','orientation_speed_rad_s','orientation_acceleration_rad_s2')
        self.speed_maxima=dict(zip(self.speed_fields,[100,200,.4,.8]))
        policy_path=self.root/'config/motion_speed_envelopes.json'
        if speed_envelope_id!='legacy':
            policy=json.loads(policy_path.read_text())
            if policy.get('schema_version')!=1 or not policy.get('revision'):raise ValueError('INVALID_SPEED_ENVELOPE')
            entry=policy['cartesian'][speed_envelope_id]
            self.speed_maxima={key:entry['max_'+key] for key in self.speed_fields}
        if any(isinstance(v,bool) or not math.isfinite(v) or v<=0 for v in self.speed_maxima.values()):raise ValueError('INVALID_SPEED_ENVELOPE_LIMITS')
        self.bounds=self.output/'site-bounds.txt';self.bounds.write_text(' '.join(map(str,lower+upper+[self.speed_maxima[k] for k in self.speed_fields]))+'\n')
        self.binding_files=[self.bounds,self.binary]
        if speed_envelope_id!='legacy':self.binding_files.append(policy_path)
        self.lock=threading.RLock();self.buffer=b'';self.closed=False
        self.log=(self.output/'session-native.jsonl').open('x')
        self.stderr=(self.output/'session-stderr.log').open('x')
        self.process=None;self.selector=selectors.DefaultSelector()
        self.events=[]
        try:
            self.process=subprocess.Popen([str(self.binary),'--session' if allow_execute else '--readonly-session',
                self.ip,str(self.stop_file),'/tmp/ares-r-'+arm+'-servo.lock',str(self.bounds)],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.stderr,bufsize=0)
            self.selector.register(self.process.stdout,selectors.EVENT_READ)
            self.ready=self._receive('startup',time.monotonic()+15,lambda:None,None)
            self.allow_execute=allow_execute
            (self.output/'manifest.json').write_text(json.dumps(dict(session_id=self.session_id,arm=arm,
                controller_ip=self.ip,allow_execute=allow_execute,auto_reconnect=False,auto_retry=False,
                binary_sha256=hashlib.sha256(self.binary.read_bytes()).hexdigest(),ready=self.ready),indent=2)+'\n')
        except BaseException:
            self.abort();raise

    def _receive(self,request_id,deadline,guard,stream):
        while True:
            guard()
            if self.stop_file.exists():raise RuntimeError('STOP_REQUESTED')
            if time.monotonic()>deadline:raise TimeoutError('JAKA_SESSION_REQUEST_TIMEOUT:'+request_id)
            if b'\n' not in self.buffer:
                if not self.selector.select(.1):
                    if self.process.poll() is not None:raise RuntimeError('JAKA_SESSION_EXITED:'+str(self.process.returncode))
                    continue
                data=os.read(self.process.stdout.fileno(),65536)
                if not data:raise RuntimeError('JAKA_SESSION_EOF')
                self.buffer+=data
                if len(self.buffer)>1024*1024:raise RuntimeError('JAKA_SESSION_PROTOCOL_OVERFLOW')
                continue
            line,self.buffer=self.buffer.split(b'\n',1)
            text=line.decode('utf-8',errors='replace');self.log.write(text+'\n');self.log.flush()
            try:row=json.loads(text)
            except ValueError:continue  # SDK startup diagnostics are preserved verbatim.
            if row.get('request_id')!=request_id:raise RuntimeError('JAKA_SESSION_REPLY_MISMATCH')
            if stream is not None:stream.write(text+'\n');stream.flush()
            if row.get('terminal'):
                if row.get('ok') is not True:raise RuntimeError('JAKA_SESSION_FAILED:'+str(row.get('error')))
                return row

    def request(self,command,path=None,*,timeout=25,guard=lambda:None,stream=None):
        if command not in ('SNAPSHOT','PREPARE','EXECUTE','CLOSE'):raise ValueError('UNKNOWN_SESSION_COMMAND')
        with self.lock:
            if self.closed:raise RuntimeError('JAKA_SESSION_CLOSED_NO_RECONNECT')
            if command=='EXECUTE' and not self.allow_execute:raise PermissionError('READONLY_SESSION')
            if path is not None:
                path=Path(path).resolve()
                if self.root/'worklog/evidence' not in path.parents:raise ValueError('SITE_INPUT_REQUIRED')
            rid=uuid.uuid4().hex;line=command+' '+rid
            if path is not None:line+=' '+json.dumps(str(path),ensure_ascii=False)
            started=time.monotonic()
            try:
                guard()
                if self.stop_file.exists():raise RuntimeError('STOP_REQUESTED')
                self.process.stdin.write((line+'\n').encode());self.process.stdin.flush()
                reply=self._receive(rid,started+timeout,guard,stream)
                self.events.append(dict(command=command,request_id=rid,started_monotonic_s=started,
                                        elapsed_s=time.monotonic()-started))
                return reply
            except BaseException:
                self.abort();raise

    def snapshot(self,arm):
        if arm!=self.arm:raise ValueError('SESSION_ARM_MISMATCH')
        row=self.request('SNAPSHOT',timeout=12)
        if row.get('controller_ip')!=self.ip or not row.get('controller_health_passed'):raise ValueError('SESSION_SNAPSHOT_IDENTITY')
        row['captured_at_unix']=time.time()
        return row

    def validate_speed(self,segment):
        if segment.speed_envelope_id!=self.speed_envelope_id:raise ValueError('SESSION_SPEED_ENVELOPE_MISMATCH')
        for key,maximum in self.speed_maxima.items():
            if not 0<getattr(segment,key)<=maximum:raise ValueError('CONFIGURED_SPEED_ENVELOPE_EXCEEDED:'+key)

    def abort(self):
        if self.closed:return
        self.closed=True
        if self.process is not None and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.stop_file.parent.mkdir(parents=True,exist_ok=True)
                self.stop_file.write_text('SESSION_UNRESPONSIVE_ABORT_UNCONFIRMED\n')
                self.process.kill();self.process.wait(timeout=5)
        self._finish()

    def _finish(self):
        (self.output/'rpc-timings.json').write_text(json.dumps(self.events,indent=2)+'\n')
        self.selector.close();self.log.close();self.stderr.close()
        if self.process is not None:
            self.process.stdin.close();self.process.stdout.close()

    def close(self):
        with self.lock:
            if self.closed:return
            try:
                self.request('CLOSE',timeout=8)
                self.process.wait(timeout=8)
            except BaseException:
                self.abort();raise
            self.closed=True;self._finish()

    def __enter__(self):return self
    def __exit__(self,kind,value,traceback):
        if kind:self.abort()
        else:self.close()
