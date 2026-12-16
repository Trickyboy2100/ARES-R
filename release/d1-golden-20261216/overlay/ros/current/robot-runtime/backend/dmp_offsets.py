#!/usr/bin/env python3
"""Register a right sieve target relative to the existing left tray reference."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import math
from pathlib import Path
import uuid

from dmp_v2 import PROFILE_FILE
from contracts import BLOCKS


SIEVE_BLOCKS = ('RD2F0', 'RD2P0')


def save(path, record):
    data = json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False)+'\n'
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        temporary.write_text(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def register(site, block, values, evidence):
    if block not in SIEVE_BLOCKS or len(values)!=6 or not all(math.isfinite(value) for value in values):
        raise ValueError('DMP_V2_SIEVE_OFFSET_INVALID')
    if not evidence.strip():
        raise ValueError('DMP_V2_OFFSET_EVIDENCE_REQUIRED')
    path = Path(site)/PROFILE_FILE
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        config = json.loads(path.read_text())
        row = config['blocks'][block]
        if row.get('revision') != BLOCKS[block]['revision']:
            raise ValueError('DMP_V2_OFFSET_PROFILE_REVISION_MISMATCH')
        stamp = datetime.now(timezone.utc)
        revision = stamp.strftime('%Y%m%dT%H%M%S%fZ')
        epic_id = BLOCKS[block]['epic_id']
        record = dict(block_id=block, datum=f'LEFT_TRAY_REFERENCE_ID{epic_id}', epic_id=epic_id, frame='DETECTION',
                      revision=revision, offset_mm_deg=list(values),
                      previous_revision=row.get('offset_revision'),
                      previous_offset_m_rad=row.get('offset_detection_m_rad'), evidence=evidence.strip())
        row.update(offset_detection_m_rad=[*(value/1000 for value in values[:3]),
                                          *(math.radians(value) for value in values[3:])],
                   offset_revision=revision, offset_evidence=evidence.strip(), offset_epic_id=epic_id,
                   commissioned=False, pre_enabled=False, pre_offset_revision=None)
        history = path.parent/'dmp_v2_offset_history'/block
        history.mkdir(parents=True, exist_ok=True)
        save(history/(revision+'.json'), record)
        save(path, config)
        return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', required=True, type=Path)
    commands = parser.add_subparsers(dest='operation', required=True)
    get = commands.add_parser('show')
    get.add_argument('block', choices=SIEVE_BLOCKS)
    edit = commands.add_parser('register')
    edit.add_argument('block', choices=SIEVE_BLOCKS)
    edit.add_argument('--offset-mm-deg', nargs=6, required=True, type=float,
                      metavar=('X', 'Y', 'Z', 'ROLL', 'PITCH', 'YAW'))
    edit.add_argument('--evidence', required=True)
    calc=commands.add_parser('calculate',help='Offline BODY matrix pair in metres, no write')
    calc.add_argument('block',choices=SIEVE_BLOCKS)
    calc.add_argument('pair',type=Path)
    args = parser.parse_args()
    if args.operation=='calculate':
        from d_pre import relative_offset
        result=relative_offset(BLOCKS[args.block],json.loads(args.pair.read_text()))
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
        return
    if args.operation=='show':
        result = json.loads((args.site/PROFILE_FILE).read_text())['blocks'][args.block]
    else:
        result = register(args.site, args.block, args.offset_mm_deg, args.evidence)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__=='__main__':
    main()
