#!/usr/bin/env python3
"""Check all twelve on the live Action using empty confirmations (no dispatch)."""
import json
import uuid

from console_adapter import BLOCKS, REVISION


def main():
    import actionlib
    import rospy
    from ares_r_manipulation_blocks.msg import RunBlockAction, RunBlockGoal

    rospy.init_node('ares_dryer_v1_check', anonymous=True)
    client = actionlib.SimpleActionClient('/ares_r/dryer/run_block', RunBlockAction)
    if not client.wait_for_server(rospy.Duration(5)):
        raise RuntimeError('DRYER_ACTION_UNAVAILABLE')
    for row in BLOCKS:
        goal = RunBlockGoal(request_id=uuid.uuid4().hex, block_id=row['ros_code'],
                            expected_profile_revision=REVISION)
        client.send_goal(goal)
        if not client.wait_for_result(rospy.Duration(5)):
            raise RuntimeError('DRYER_ACTION_RESULT_TIMEOUT')
        result = client.get_result()
        assert result.block_id == row['ros_code']
        assert not result.success and result.terminal_state == 'REJECTED_NO_DISPATCH'
        assert result.code == 'INVALID_OR_UNCONFIRMED_GOAL'
        print(json.dumps(dict(block=result.block_id, code=result.code)))


if __name__ == '__main__':
    main()
