#!/usr/bin/env python3
"""ROS-free transport. Motion remains owned by the existing canonical Console."""
import json
import hashlib
import sqlite3
import time
from pathlib import Path
from urllib.request import Request, urlopen

VERSION = '1.1'
ALIAS = 'function-AA0F0-B-v1.1'
PARAMETERS_SHA = 'ca147cf77bdffcbbae8025aaefd19a233194e33ae9982067601679499d5aa31f'
PROFILES = {
    'legacy': (VERSION, ALIAS, PARAMETERS_SHA, '/ares_r/aa0f0_b/fetch_hold'),
    'formal': ('2.0', 'function-AA0F0-v2.0',
               'b569775251b25b89d45bd9365e3eb3f2e55cb4ec6fd6ee8774f13cc2877a845f',
               '/ares_r/aa0f0/fetch_hold'),
}


class RequestLedger:
    """Persist the dispatch intent before HTTP. Unknown starts never redispatch."""
    def __init__(self, path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(str(self.path)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT)')

    def claim(self, goal):
        digest=hashlib.sha256(json.dumps(goal,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        with sqlite3.connect(str(self.path)) as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT digest,result FROM requests WHERE id=?',(goal['request_id'],)).fetchone()
            if row:
                if row[0]!=digest: raise ValueError('REQUEST_ID_CONTENT_CHANGED')
                return False,json.loads(row[1]) if row[1] else dict(success=False,terminal_state='UNCERTAIN',code='DUPLICATE_NO_REDISPATCH',run_id='')
            db.execute('INSERT INTO requests VALUES (?,?,NULL)',(goal['request_id'],digest))
            return True,None

    def finish(self, request_id, result):
        with sqlite3.connect(str(self.path)) as db:
            db.execute('UPDATE requests SET result=? WHERE id=?',(json.dumps(result),request_id))


class Transport:
    def __init__(self, base, sleep=time.sleep, clock=time.monotonic, profile='legacy'):
        self.base, self.sleep, self.clock = base.rstrip('/'), sleep, clock
        self.version,self.alias,self.parameters_sha,self.action = PROFILES[profile]

    def api(self, name, body=None):
        request = Request(self.base+'/api/demo-console/'+name,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=120 if name == 'start' else 10) as stream:
            return json.load(stream)

    def run(self, goal, feedback, cancelled):
        run_id, attempted = '', False
        try:
            if goal.get('capability_version') != self.version:
                raise ValueError('VERSION_MISMATCH')
            if not goal.get('request_id') or not all(goal.get(k) is True for k in
                    ('onsite_observer_confirmed','prepared_environment_confirmed','empty_hand_confirmed')):
                raise ValueError('CONFIRMATIONS_REQUIRED')
            entry = next(x for x in self.api('catalog')['demos'] if x['alias'] == self.alias)
            if entry.get('parameters_sha256') != self.parameters_sha:
                raise ValueError('PROFILE_REVISION_MISMATCH')
            if cancelled():
                return dict(success=False, code='CANCELLED_BEFORE_DISPATCH', terminal_state='STOPPED', run_id='')
            attempted = True
            job = self.api('start', dict(goal, alias=self.alias, authorization='RUN '+self.alias))
            run_id = job.get('run_id','')
            if not run_id:
                raise RuntimeError('START_RESPONSE_UNCERTAIN_NO_AUTOMATIC_RETRY')
            stopping, failed_since = False, None
            while True:
                if job.get('run_id') != run_id or job.get('alias') != self.alias:
                    raise RuntimeError('RUN_BINDING_CHANGED')
                if job.get('parameters_sha256') not in (None, self.parameters_sha):
                    raise RuntimeError('RUN_PROFILE_CHANGED')
                feedback(dict(run_id=run_id,stage=job.get('stage',''),state=job['state'],elapsed_s=job.get('elapsed_s',0.0)))
                if job['state'] in ('SUCCEEDED','FAULT','STOPPED','RECOVERY_REQUIRED'):
                    result = job.get('result') or {}
                    success = (job['state']=='SUCCEEDED' and result.get('success') is True
                        and result.get('terminal_state')=='HELD_CONFIRMED'
                        and result.get('post_lift_verification_performed') is False
                        and bool(result.get('payload_session_id')))
                    return dict(success=success, code='FETCH_HOLD_COMPLETED' if success else str(job.get('error') or 'TASK_NOT_COMPLETED'),
                        terminal_state='HELD_CONFIRMED' if success else ('UNCERTAIN' if job['state']=='SUCCEEDED' else job['state']),
                        run_id=run_id,payload_session_id=result.get('payload_session_id',''),
                        evidence_uri=job.get('business_output',job.get('output','')),post_lift_verification_performed=False,
                        capability_version=self.version,parameters_sha256=self.parameters_sha)
                if cancelled() and not stopping:
                    self.api('start',dict(operation='cancel_capability_run',run_id=run_id,
                        request_id=goal['request_id'],alias=self.alias,authorization='CANCEL '+self.alias))
                    stopping = True
                self.sleep(.5)
                try:
                    job = self.api('status')
                    failed_since = None
                except (OSError, ValueError):
                    if failed_since is None: failed_since = self.clock()
                    if self.clock()-failed_since > 15: raise
        except Exception as error:
            return dict(success=False,code=str(error),terminal_state='UNCERTAIN' if attempted else 'REJECTED_NO_DISPATCH',
                run_id=run_id,automatic_retry=False,backend_task_may_continue=attempted)
