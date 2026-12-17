"""Evidence-backed dryer feedback. Each record belongs to the current run."""
import json
from pathlib import Path
import re
import math

from contracts import execution_row


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def lift_sample(line, plan):
    fields = dict(token.split('=',1) for token in line.split()[1:] if '=' in token)
    if not plan or fields.get('plan_id')!=plan or fields.get('arm')!='right' or fields.get('matched')!='1':
        return None
    try:
        xyz = [[float(v) for v in fields[name].split(',')] for name in ('target_mm','actual_mm')]
        if any(len(row)!=3 or not all(map(math.isfinite,row)) for row in xyz):
            return None
        clock = float(fields['monotonic_s'])
        if (math.isfinite(clock) and clock>0 and 0<=float(fields['tcp_error_mm'])<=3
                and 0<=float(fields['joint_error_rad'])<=.000873 and math.dist(*xyz)<=3.01):
            return dict(monotonic_s=clock, plan_id=plan, target_mm=xyz[0], actual_mm=xyz[1],proof='LIFT_READBACK')
    except (ValueError, KeyError):
        return None


def observe(root, job, log, offset):
    family = execution_row(job).get('family')
    if family not in ('reset','u0','v16','scale_v3','dryer','dmp_v2','dual_transfer'):
        return offset, {}
    events = list(job.get('slot_events', []))
    stage = job.get('stage', '')
    action = job['demo_id'][3]
    marks = {e['stage'] for e in events if e['state'] == 'CONFIRMED'}

    def append(name, state='CONFIRMED', reference='', payload='', **evidence):
        if state == 'CONFIRMED' and name in marks:
            return
        events.append(dict(stage=name, state=state, evidence=reference,
                           sequence=len(events)+1, **evidence,
                           payload_state=payload or job.get('payload_state', 'UNKNOWN')))
        if state == 'CONFIRMED':
            marks.add(name)

    worker = Path(job['output']) / 'native-run'
    sequence = 'pregrasp-advance-close' if action == 'F' else 'place-release-retreat'
    plan = read_json(worker / (sequence + '-sequence-plan.json')).get('plan_id', '')
    if family!='scale_v3' and isinstance(plan, str) and re.fullmatch(r'[0-9a-f]{32}', plan):
        directory = root / 'worklog/evidence/manual-pose' / plan / 'execute'
        for path in sorted(directory.glob('gripper-before-*.json')):
            record = read_json(path)
            if record.get('state') != 'PASS' or record.get('motion_sent') is not True:
                continue
            if action == 'F' and path.name == 'gripper-before-2.json' and record.get('target_raw') == 0:
                append('GRASP_CONFIRMED', reference=str(path), payload='HELD_CONFIRMED')
            if action == 'P' and record.get('target_raw') == 400:
                append('GRIPPER_RELEASE_CONFIRMED', reference=str(path),
                       payload='RELEASED_CONFIRMED' if family=='dmp_v2' else 'GRIPPER_OPEN_CONFIRMED')

    try:
        with Path(log).open('rb') as stream:
            stream.seek(offset)
            while True:
                start = stream.tell()
                raw = stream.readline()
                if not raw.endswith(b'\n'):
                    offset = start
                    break
                line = raw.decode('utf-8', 'replace')
                if line.startswith('{'):
                    try:
                        value = json.loads(line)
                    except ValueError:
                        continue
                    if value.get('progress') in ('START', 'END') and value.get('stage'):
                        stage = value['stage']
                        append(stage, value.get('state') or value['progress'], str(log),
                               value.get('payload_state','') if family in ('scale_v3','dmp_v2','u0','v16') else '',
                               **{k:value[k] for k in ('proof','monotonic_s') if k in value})
                elif action == 'F' and plan and 'GRASP_CONFIRMED' in marks:
                    if line.startswith('DRYER_LIFT_READBACK '):
                        sample=lift_sample(line,plan)
                        if sample:
                            append('LIFT_CONFIRMED',reference=str(log),payload='HELD_CONFIRMED',**sample)
                    elif (family in ('dryer','dmp_v2') and line.startswith('DRYER_ARRIVAL arm=right plan_id='+plan+' ')
                            and ' phase=LIFT_AND_WITHDRAW ' in line and ' actual_mm=' in line):
                        append('LIFT_WITHDRAW_CONFIRMED', reference=str(log), payload='HELD_CONFIRMED')
                    elif family!='dmp_v2' and line.startswith('LOWER_CENTER_ARRIVED gap_s=') and 'LIFT_WITHDRAW_CONFIRMED' in marks:
                        append('LOWER_CENTER_CONFIRMED', reference=str(log), payload='HELD_CONFIRMED')
    except OSError:
        pass
    if events != job.get('slot_events', []):
        fields = dict(stage=stage, slot_events=events)
        if family in ('scale_v3','dmp_v2','u0','v16'):
            credible = ('HELD_CONFIRMED','RELEASED_CONFIRMED')
            state = next((event['payload_state'] for event in reversed(events)
                          if event['state']=='CONFIRMED' and event['payload_state'] in credible), None)
            if state:
                fields['payload_state'] = state
        return offset, fields
    return offset, {}
