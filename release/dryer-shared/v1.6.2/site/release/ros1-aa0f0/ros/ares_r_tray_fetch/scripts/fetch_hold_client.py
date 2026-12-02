#!/usr/bin/env python3
import argparse
import json
import uuid
import actionlib
import rospy
from ares_r_tray_fetch.msg import FetchHoldAction,FetchHoldGoal
from ares_r_tray_fetch_transport import PROFILES

p=argparse.ArgumentParser();p.add_argument('--execute',action='store_true');p.add_argument('--request-id',default=None);p.add_argument('--profile',choices=tuple(PROFILES),default='legacy');a=p.parse_args()
if not a.execute:
    print('未启动运动。右臂空手、ID1料盘就绪且现场确认后加 --execute。'+('旧版还要求从右前高位开始。' if a.profile=='legacy' else '正式版从当前静止位姿扫描。'));raise SystemExit(0)
version,_,_,action=PROFILES[a.profile]
rospy.init_node('aa0f0_b_client',anonymous=True)
c=actionlib.SimpleActionClient(action,FetchHoldAction)
if not c.wait_for_server(rospy.Duration(10)): raise SystemExit('ROS Action unavailable; no start sent')
c.send_goal(FetchHoldGoal(request_id=a.request_id or 'ros-'+uuid.uuid4().hex,capability_version=version,
    onsite_observer_confirmed=True,prepared_environment_confirmed=True,empty_hand_confirmed=True),
    feedback_cb=lambda x:print(json.dumps(dict(stage=x.stage,state=x.state,elapsed_s=x.elapsed_s),ensure_ascii=False),flush=True))
try:
    c.wait_for_result(); print(c.get_result())
except KeyboardInterrupt:
    c.cancel_goal();print('已请求取消；须等待后台停止结果，不自动重发。')
