"""B V1.3 read-only settling: unchanged joint tolerance, recorded slow reads."""
import json
import math
from pathlib import Path
import time
import subprocess


def native_start_error_deg(rows, target):
    snapshots = [row for row in rows if row.get('event') == 'snapshot']
    q = snapshots[-1].get('actual_rad', []) if snapshots else []
    if len(q) != 6 or len(target) != 6:
        raise ValueError('CONTACT_NATIVE_SNAPSHOT_MISSING')
    errors = [abs(float(a) - float(b)) for a, b in zip(q, target)]
    if not all(math.isfinite(v) for v in errors):
        raise ValueError('CONTACT_NATIVE_SNAPSHOT_INVALID')
    return math.degrees(max(errors))


def native_events(text):
    rows = []
    for line in text.splitlines():
        if line.startswith('{'):
            row = json.loads(line)
            if isinstance(row, dict):
                rows.append(row)
    return rows


def await_contact_native_start(live, sender, path, evidence):
    # Compare with the actual first sample of the validated sender file.
    target = [float(v) for v in Path(path).read_text().splitlines()[4].split()]
    deadline = time.monotonic() + 3.0
    threshold_deg = .02  # Deployed native sender start gate; never overridden.
    samples = []
    consecutive = 0
    while time.monotonic() < deadline:
        live.check_cancelled()
        result = subprocess.run([str(sender), 'snapshot'], capture_output=True,
                                text=True, timeout=max(.01, deadline-time.monotonic()))
        if result.returncode:
            raise RuntimeError('CONTACT_NATIVE_SNAPSHOT_FAILED: ' + (result.stderr or result.stdout).strip())
        error = native_start_error_deg(native_events(result.stdout), target)
        samples.append(error)
        Path(evidence).write_text(json.dumps(dict(tolerance_deg=threshold_deg, errors_deg=samples))+'\n')
        # A single snapshot can catch the arm while it is still settling.
        consecutive = consecutive + 1 if error <= threshold_deg else 0
        if consecutive >= 2 and error <= threshold_deg / 2:
            return
        time.sleep(.08)
    raise RuntimeError('CONTACT_NATIVE_START_NOT_SETTLED: max_joint_error_deg=%.5f limit_deg=%.2f; evidence=%s' %
                       (samples[-1] if samples else float("nan"), threshold_deg, evidence))


def run_contact_native_send(send, log, path):
    try:
        return send()
    except Exception as error:
        if Path(log).is_file():
            rows = native_events(Path(log).read_text())
            if any(row.get('event') == 'failed' and row.get('reason') == 'start moved; replan' for row in rows):
                target = [float(v) for v in Path(path).read_text().splitlines()[4].split()]
                gap = native_start_error_deg(rows, target)
                raise RuntimeError('CONTACT_NATIVE_START_MISMATCH: max_joint_error_deg=%.5f limit_deg=0.02; evidence=%s' %
                                   (gap, log)) from error
        raise


def await_arrival_recorded(sample,target,*,evidence_path,timeout_s=8.,
                          clock=time.monotonic,sleep=time.sleep,event=lambda *a:None):
    from ares_r.motion.arrival_contract import await_arrival,ARRIVAL_TOLERANCE_RAD
    started=clock();rows=[];path=Path(evidence_path)
    proof=dict(state='SETTLING',target_joints_rad=list(target),timeout_s=timeout_s,
               tolerance_deg=math.degrees(ARRIVAL_TOLERANCE_RAD),samples=rows)
    def save():
        proof['elapsed_s']=clock()-started
        temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps(proof,indent=2)+'\n');temporary.replace(path)
    def observed():
        begin=clock()
        try:
            row=sample()
            q=row.get('joints_rad',[])
            error=max(abs(float(a)-float(b)) for a,b in zip(q,target)) if len(q)==6 else None
            rows.append(dict(sample=row,read_wall_s=clock()-begin,
                             max_joint_error_deg=None if error is None else math.degrees(error)))
            save();return row
        except BaseException as error:
            rows.append(dict(read_wall_s=clock()-begin,error=str(error)));save();raise
    try:
        result=await_arrival(observed,target,timeout_s=timeout_s,clock=clock,sleep=sleep,event=event)
        proof['state']='ARRIVED';save();result['arrival_evidence_path']=str(path);return result
    except BaseException as error:
        proof.update(state='FAULT',error=str(error));save()
        if str(error)=='ARRIVAL_NOT_CONFIRMED':
            last=rows[-1] if rows else {}
            raise RuntimeError('ARRIVAL_NOT_CONFIRMED: samples=%d last_error_deg=%s in_position=%s read_wall_s=%s; evidence=%s' %
                (len(rows),last.get('max_joint_error_deg'),last.get('sample',{}).get('in_position'),last.get('read_wall_s'),path)) from error
        raise
