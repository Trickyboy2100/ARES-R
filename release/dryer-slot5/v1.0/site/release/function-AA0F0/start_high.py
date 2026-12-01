"""Versioned start prefix: named high pose via the shared controller MoveL backend."""
import argparse
import json
import os
from pathlib import Path
import sys


def high_segment(site, parameters):
    from ares_r.motion.stage_motion import MotionSegment, digest
    config = parameters['start_motion']
    if config['backend'] != 'JAKA_MOVEL':
        raise ValueError('V12_START_REQUIRES_JAKA_MOVEL')
    registry = json.loads((site / 'config/arm_pose_registry.json').read_text())
    pose = registry['poses'][config['pose_id']]
    if pose['arm'] != 'right' or digest(pose['T_body_tcp']) != config['target_pose_sha256']:
        raise ValueError('NAMED_HIGH_POSE_CHANGED')
    # The named preparation pose is absolute, not a detected grasp target:
    # task-specific grasp bias is applied later by the unchanged B pipeline.
    return MotionSegment('MOVE_RIGHT_FRONT_HIGH', 'right', pose['T_body_tcp'],
                         'JAKA_MOVEL', config['speed_mm_s'], config['acceleration_mm_s2'])


def run(site, output, parameters, *, driver, execute=False):
    from ares_r.motion.stage_motion import StageMotion
    segment = high_segment(site, parameters)
    motion = StageMotion({'JAKA_MOVEL': driver})
    prepared = motion.prepare(segment, output)
    if not execute:
        return dict(motion_sent=False, controller_ik_only=True,
                    target_body=segment.target_body, prepared=prepared)
    result = motion.execute(segment, prepared, output)
    if result.get('success') is not True or result.get('state') != 'ARRIVED':
        raise ValueError('HIGH_ARRIVAL_NOT_VERIFIED')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('prepare', 'execute'))
    parser.add_argument('--version', choices=('1.2','1.3','1.4'), default='1.2')
    parser.add_argument('--site', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    site = args.site.resolve()
    sys.path[:0] = [str(site / 'src'), str(site / 'release/function-AA0F0'),
                   str(site.parent / 'ARES-R-ROS-BUSINESS-20261113/release/ros1-business-blocks')]
    from biased import verify
    from base_monitor import BaseMonitor
    from blocks.live_payload import read_tool
    from ares_r.motion.stage_motion import JakaMoveLDriver
    from ares_r.motion.mirror_native import snapshot
    from urllib.request import Request, urlopen
    calibration, parameters = verify(site, args.version)
    if read_tool(site)['tool_revision'] != calibration['tool_revision']:
        raise ValueError('CALIBRATION_TOOL_CHANGED')
    execute = args.mode == 'execute'
    owner = os.environ.get('ARES_R_DEMO_CONSOLE_TOKEN')
    if execute and not owner:
        raise PermissionError('CANONICAL_OWNER_REQUIRED')
    output = args.output.resolve()
    if site / 'worklog/evidence' not in output.parents:
        raise ValueError('SITE_EVIDENCE_REQUIRED')
    output.mkdir(parents=True, exist_ok=False)
    monitor = BaseMonitor(None).start()
    def invalidate(reason):
        if not execute:
            raise AssertionError('READONLY_PREPARATION_CANNOT_INVALIDATE_OR_EXECUTE')
        url = os.environ.get('ARES_R_ROUNDTRIP_API_URL', 'http://127.0.0.1:8775')
        request = Request(url + '/api/scene/invalidate',
                          data=json.dumps(dict(reason=reason)).encode(),
                          headers={'Content-Type': 'application/json'}, method='POST')
        with urlopen(request, timeout=10) as response:
            json.load(response)
    try:
        monitor.wait_ready()
        driver = JakaMoveLDriver(site,
            snapshot=lambda arm: snapshot(site / 'native/jaka_joint_mirror', arm),
            guard=lambda: monitor.snapshot(), invalidate=invalidate,
            stop_file=output / 'stop.request',
            owner_token=owner or 'READONLY_CONTROLLER_IK_ONLY')
        result = run(site, output, parameters, driver=driver, execute=execute)
        (output / 'start-result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result), flush=True)
    finally:
        monitor.close()


if __name__ == '__main__':
    main()
