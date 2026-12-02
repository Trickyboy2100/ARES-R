"""Read-only admission checks before expensive ScanPick preparation.

These checks never clear a payload session or send a hardware command. The
canonical executor repeats its own admission checks immediately before motion.
"""
import json
from contextlib import closing
from pathlib import Path
import socket
import sqlite3
import time


def check_pick_start(root, *, connect=None):
    root = Path(root)
    started = time.monotonic()
    database = root / 'worklog/runtime/ros-business-payloads.sqlite'
    if database.exists():
        # Read-only mode must not create a replacement DB or schema on errors.
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True,
                                     timeout=1.0)) as db:
            active = db.execute("SELECT id,state FROM payloads WHERE state IN "
                                "('HELD_CONFIRMED','PICK_IN_PROGRESS','UNCERTAIN')").fetchall()
        if active:
            raise RuntimeError('EXISTING_PAYLOAD_OR_RECOVERY_REQUIRED: 已有持物记录；若已人工放回且空手，需先登记人工释放。' +
                               json.dumps(active, ensure_ascii=False))
    config = json.loads((root / 'config/system.json').read_text())['epic']
    host, port = config['host'], int(config['port'])
    try:
        with (connect or socket.create_connection)((host, port), timeout=1.0):
            pass
    except OSError as error:
        raise RuntimeError('EPIC5700_UNAVAILABLE: 请启动Epic 5700通信服务；%s:%s: %s' % (host, port, error)) from error
    return dict(state='PASS', physical_motion=False, active_payloads=[],
                epic_endpoint='%s:%s' % (host, port),
                epic_port_open=True, detection_verified=False,
                elapsed_s=time.monotonic() - started)
