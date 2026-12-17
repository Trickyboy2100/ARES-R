"""Read-only stop verification for versioned dual-arm transfer faults."""

from concurrent.futures import ThreadPoolExecutor
import json
import math
import time


ARMS=('left','right')
MAX_JOINT_SPREAD_RAD=math.radians(.05)


def classify_samples(samples):
    if len(samples)!=3 or any(row.get('controller_health_passed') is not True for row in samples):
        return 'HEALTH_UNCONFIRMED'
    if any(len(row.get('actual_rad',[]))!=6 or not all(math.isfinite(q) for q in row['actual_rad'])
           for row in samples):
        return 'JOINT_FEEDBACK_INVALID'
    if any(row.get('in_position') is not True for row in samples):
        return 'CONTROLLER_IN_POSITION_UNCONFIRMED'
    if any(max(q)-min(q)>MAX_JOINT_SPREAD_RAD for q in zip(*(row['actual_rad'] for row in samples))):
        return 'JOINTS_NOT_STABLE'
    if any(row.get('tool_id')!=samples[0].get('tool_id') or row.get('tool_mm_rad')!=samples[0].get('tool_mm_rad')
           for row in samples[1:]):
        return 'TOOL_BINDING_CHANGED'
    return 'STOP_CONFIRMED'


def verify_dual_stop(site, output, owner_token):
    from ares_r.motion.jaka_session import JakaMotionSession

    def read_arm(arm):
        samples=[]
        try:
            directory=output/arm
            # The command worker's latched stop file stays intact. This session
            # has its own readonly lifetime and cannot issue movement commands.
            with JakaMotionSession(site,arm,owner_token=owner_token,stop_file=directory/'readonly.stop',
                                   output=directory,allow_execute=False) as session:
                for index in range(3):
                    if index:
                        time.sleep(.2)
                    samples.append(session.snapshot(arm))
            return dict(state=classify_samples(samples),samples=samples)
        except (OSError, RuntimeError, ValueError) as error:
            return dict(state='STOP_UNCONFIRMED', error=str(error), samples=samples)

    with ThreadPoolExecutor(max_workers=2) as pool:
        arms=dict(zip(ARMS,pool.map(read_arm,ARMS)))
    verified=all(row['state']=='STOP_CONFIRMED' for row in arms.values())
    report=dict(verified=verified,arms=arms,method='READONLY_CONTROLLER_IN_POSITION_AND_STABLE_JOINTS',
                captured_at_unix=time.time())
    path=output/'stop-verification.json'
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return dict(report,evidence_uri=str(path))
