#!/usr/bin/env python3
"""ROS1 RunBlock ABI for the twelve dryer codes, bound to canonical readiness."""
import json
from urllib.request import Request, urlopen

from console_adapter import BLOCKS, REVISION

BY_ROS_CODE = {row['ros_code']: row for row in BLOCKS}


def backend_call(base_url, method, *args):
    request = Request(f'{base_url.rstrip("/")}/v1/call',
                      data=json.dumps(dict(method=method, args=args)).encode(),
                      headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def admission(goal, call):
    code = goal['block_id']
    row = BY_ROS_CODE.get(code)
    result = dict(success=False, terminal_state='REJECTED_NO_DISPATCH', block_id=code)
    if row is None:
        return dict(result, code='UNKNOWN_DRYER_BLOCK')
    if goal['expected_profile_revision'] != REVISION:
        return dict(result, code='PROFILE_REVISION_MISMATCH')
    if not goal['request_id'] or not (goal['onsite_observer_confirmed'] and
                                     goal['prepared_environment_confirmed']):
        return dict(result, code='INVALID_OR_UNCONFIRMED_GOAL')
    if goal['target_id_or_slot_id'] not in ('', str(row['slot'])):
        return dict(result, code='DRYER_SLOT_MISMATCH')
    try:
        catalog = call('demo_console_catalog')['demos']
    except (OSError, ValueError, KeyError) as error:
        return dict(result, code='CANONICAL_CATALOG_UNAVAILABLE', message=str(error))
    entry = next((item for item in catalog if item.get('ros_code') == code
                  and item.get('profile_revision') == REVISION), None)
    if entry is None:
        return dict(result, code='CANONICAL_BLOCK_NOT_REGISTERED')
    return dict(result, code=entry['blocked_code'], stage='ADMISSION',
                native_code=row['native_code'], version=entry['capability_version'],
                message=entry['verification_note'])


def main():
    import actionlib
    import rospy
    from ares_r_manipulation_blocks.msg import RunBlockAction, RunBlockResult

    rospy.init_node('ares_r_dryer_v1')
    base_url = rospy.get_param('~canonical_base_url', 'http://127.0.0.1:8766')

    def goal(handle):
        message = handle.get_goal()
        result = admission({name: getattr(message, name) for name in message.__slots__},
                           lambda method: backend_call(base_url, method))
        handle.set_rejected(RunBlockResult(
            success=False, code=result['code'], terminal_state=result['terminal_state'],
            block_id=message.block_id, details_json=json.dumps(result, ensure_ascii=False),
        ), result.get('message', result['code']))

    server = actionlib.ActionServer('/ares_r/dryer/run_block', RunBlockAction,
                                    goal, auto_start=False)
    server.start()
    rospy.spin()


if __name__ == '__main__':
    main()
