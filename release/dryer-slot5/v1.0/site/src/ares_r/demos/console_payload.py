"""Operator reconciliation of the existing right-arm payload ledger."""
import json
import sqlite3
import time
import uuid
from contextlib import closing


def _active(db):
    return db.execute(
        "SELECT id,object_type,state,evidence FROM payloads WHERE state IN "
        "('HELD_CONFIRMED','PICK_IN_PROGRESS','UNCERTAIN') ORDER BY id"
    ).fetchall()


def status(root):
    path = root / 'worklog/runtime/ros-business-payloads.sqlite'
    if not path.exists():
        return dict(state='UNREGISTERED')
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        rows = _active(db)
        try:
            manual = db.execute(
                'SELECT state FROM console_payload_corrections ORDER BY rowid DESC LIMIT 1'
            ).fetchone()
        except sqlite3.OperationalError as error:
            if 'no such table' not in str(error):
                raise
            manual = None
    if not rows:
        return dict(state='EMPTY' if manual and manual[0] == 'EMPTY' else 'UNREGISTERED')
    if len(rows) == 1 and json.loads(rows[0][3]).get('manual_held_unbound'):
        return dict(state='MANUAL_HELD_UNBOUND')
    return dict(state=rows[0][2] if len(rows) == 1 else 'UNCERTAIN',
                sessions=[dict(id=row[0], object_type=row[1], state=row[2]) for row in rows])


def reconcile(root, state, run_id):
    if state not in ('EMPTY', 'HELD'):
        raise ValueError('EXPLICIT_PAYLOAD_STATE_REQUIRED')
    path = root / 'worklog/runtime/ros-business-payloads.sqlite'
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path), timeout=3)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS payloads (id TEXT PRIMARY KEY, object_type TEXT, '
                   'tool_revision TEXT, geometry_revision TEXT, evidence TEXT, state TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS console_payload_corrections '
                   '(at_unix REAL, state TEXT, run_id TEXT, previous_sessions TEXT)')
        rows = _active(db)
        db.execute('INSERT INTO console_payload_corrections VALUES (?,?,?,?)',
                   (time.time(), state, run_id, json.dumps([row[:3] for row in rows])))
        unchanged_held = (state == 'HELD' and len(rows) == 1 and
                          (rows[0][2] == 'HELD_CONFIRMED' or
                           json.loads(rows[0][3]).get('manual_held_unbound')))
        if not unchanged_held:
            next_state = 'RELEASED_CONFIRMED' if state == 'EMPTY' else 'MANUAL_SUPERSEDED'
            db.executemany('UPDATE payloads SET state=? WHERE id=?',
                           [(next_state, row[0]) for row in rows])
            if state == 'HELD':
                db.execute('INSERT INTO payloads VALUES (?,?,?,?,?,?)',
                           (uuid.uuid4().hex, 'unknown', '', '',
                            json.dumps(dict(manual_held_unbound=True, run_id=run_id)), 'UNCERTAIN'))
    return status(root)
