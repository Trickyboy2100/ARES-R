"""Task-owned CPU preparation process, warmed asynchronously, with no retry.

The caller supplies a pure worker command. Each job binds fresh input/output
files by hash; no scene, trajectory or controller state is cached here.
"""
import hashlib
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time
import uuid


class PreparationWorker:
    def __init__(self, command, output, *, cwd, env=None, guard=lambda: None):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=False)
        self.guard = guard
        self.guard()
        self.started = time.monotonic()
        self.events = []
        self.buffer = b''
        self.ready = False
        self.closed = False
        self.stderr = (self.output/'stderr.log').open('x')
        self.selector = selectors.DefaultSelector()
        try:
            self.process = subprocess.Popen(list(map(str, command)), cwd=cwd, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
                bufsize=0, start_new_session=True)
            self.selector.register(self.process.stdout, selectors.EVENT_READ)
        except BaseException:
            self.selector.close(); self.stderr.close()
            raise

    def _receive(self, expected, deadline):
        while True:
            self.guard()
            if time.monotonic() >= deadline:
                raise TimeoutError('PREPARATION_WORKER_DEADLINE')
            if b'\n' not in self.buffer:
                if not self.selector.select(.05):
                    if self.process.poll() is not None:
                        raise RuntimeError('PREPARATION_WORKER_EXITED')
                    continue
                data = os.read(self.process.stdout.fileno(), 65536)
                if not data:
                    raise RuntimeError('PREPARATION_WORKER_EOF')
                self.buffer += data
                if len(self.buffer) > 65536:
                    raise RuntimeError('PREPARATION_WORKER_PROTOCOL_OVERFLOW')
                continue
            line, self.buffer = self.buffer.split(b'\n', 1)
            row = json.loads(line)
            if row.get('request_id') != expected or row.get('physical_motion') is not False:
                raise RuntimeError('PREPARATION_WORKER_REPLY_MISMATCH')
            if row.get('ok') is not True:
                raise RuntimeError('PREPARATION_WORKER_FAILED: '+str(row.get('error')))
            return row

    def check(self, source, destination, *, timeout):
        if self.closed:
            raise RuntimeError('PREPARATION_WORKER_CLOSED_NO_RESTART')
        source, destination = Path(source).resolve(), Path(destination).resolve()
        if destination.exists():
            raise FileExistsError('refusing stale preparation output')
        started = time.monotonic(); deadline = started+timeout
        try:
            if not self.ready:
                row = self._receive('startup', deadline)
                self.events.append(dict(stage='WARMUP', consumed_after_start_s=time.monotonic()-self.started,
                    ready_after_start_s=(row['ready_at_monotonic_s']-self.started
                        if 'ready_at_monotonic_s' in row else None), **row))
                self.ready = True
            self.guard()
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            rid = uuid.uuid4().hex
            request = dict(request_id=rid, input=str(source), output=str(destination), input_sha256=digest)
            self.process.stdin.write((json.dumps(request)+'\n').encode()); self.process.stdin.flush()
            row = self._receive(rid, deadline)
            if (row.get('input_sha256') != digest or
                    hashlib.sha256(source.read_bytes()).hexdigest() != digest or
                    hashlib.sha256(destination.read_bytes()).hexdigest() != row.get('output_sha256')):
                raise RuntimeError('PREPARATION_WORKER_FILE_BINDING_CHANGED')
            self.events.append(dict(stage='CHECK', elapsed_s=time.monotonic()-started, **row))
            self._save()
            return json.loads(destination.read_text())
        except BaseException:
            self.close()
            raise

    def _save(self):
        (self.output/'timings.json').write_text(json.dumps(self.events, indent=2)+'\n')

    def close(self):
        if self.closed:
            return
        self.closed = True
        # Kill the owned process group, including a compiler spawned by warmup.
        try:
            os.killpg(self.process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL); self.process.wait(timeout=2)
        self._save()
        self.selector.close(); self.stderr.close()
        self.process.stdin.close(); self.process.stdout.close()
