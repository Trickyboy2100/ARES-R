#!/usr/bin/env python3
"""ROS Noetic adapter using the existing RunBlock action ABI."""
import json
from pathlib import Path
import threading

import actionlib
import rospy
from actionlib_msgs.msg import GoalStatus
from std_srvs.srv import Trigger, TriggerResponse
from ares_r_manipulation_blocks.msg import BusinessFeedback, RunBlockAction, RunBlockFeedback, RunBlockResult

from contracts import BLOCKS
from v16_contract import resolve
from u14_contract import register
register(BLOCKS)
from ares_r.ros_function_interface import current_routes, require_current
from transport import backend_call, run


class Node:
    def __init__(self):
        self.url=rospy.get_param('~canonical_base_url','http://127.0.0.1:8766')
        self.lock=threading.Lock()
        self.active=None
        name=rospy.get_param('~action_name','/ares_r/dryer/run_block')
        live = name == '/ares_r/dryer/run_block'
        default_topic = '/ares_r/action/feedback' if live else name + '/business_feedback'
        topic = rospy.get_param('~business_feedback_topic', default_topic)
        self.business_feedback = rospy.Publisher(topic, BusinessFeedback, queue_size=100)
        self.center_feedback = None
        if rospy.get_param('~forward_center_restore_feedback', live):
            from ares_r_center_restore.msg import CenterRestoreActionFeedback
            center_topic = rospy.get_param('~center_feedback_topic', '/ares_r/center_restore/feedback')
            self.center_feedback = rospy.Subscriber(center_topic, CenterRestoreActionFeedback,
                                                   self.forward_center, queue_size=100)
        self.server=actionlib.ActionServer(name,RunBlockAction,
                                            self.goal,self.cancel,auto_start=False)
        self.server.start()
        self.status_service=rospy.Service(name.rsplit('/',1)[0]+'/get_status',Trigger,self.get_status)
        self.catalog_service=rospy.Service(name.rsplit('/',1)[0]+'/get_catalog',Trigger,self.get_catalog)

    def forward_center(self, message):
        states = {
            GoalStatus.PENDING: 'PREPARING', GoalStatus.ACTIVE: 'RUNNING',
            GoalStatus.PREEMPTING: 'STOPPING', GoalStatus.RECALLING: 'STOPPING',
            GoalStatus.SUCCEEDED: 'SUCCEEDED', GoalStatus.ABORTED: 'FAULT',
            GoalStatus.PREEMPTED: 'STOPPED', GoalStatus.RECALLED: 'STOPPED',
            GoalStatus.REJECTED: 'REJECTED', GoalStatus.LOST: 'UNKNOWN',
        }
        row = message.feedback
        self.business_feedback.publish(BusinessFeedback(
            action_name='RAWU0-02', run_id=row.run_id, stage=row.stage,
            state=states.get(message.status.status, 'UNKNOWN'), phase=row.phase,
            payload_state='UNKNOWN', elapsed_s=row.elapsed_s))

    def publish_feedback(self, handle, code, row):
        handle.publish_feedback(RunBlockFeedback(**row))
        self.business_feedback.publish(BusinessFeedback(action_name=code, **row))

    def get_status(self, _request):
        try:
            status=backend_call(self.url,'slot_query')
            return TriggerResponse(success=True,message=json.dumps(status,ensure_ascii=False))
        except (OSError, RuntimeError, ValueError) as error:
            return TriggerResponse(success=False,message=json.dumps(dict(code='STATUS_UNAVAILABLE',error=str(error))))

    def get_catalog(self, _request):
        from ares_r.ros_function_interface import contract_status
        try:
            catalog=backend_call(self.url,'slot_catalog')
            for row in catalog['functions']:
                if row['callable']:
                    error=contract_status(row,resolve)
                    if error:
                        row.update(callable=False,status='PENDING_BINDING',reason=error)
            return TriggerResponse(success=True,message=json.dumps(catalog,ensure_ascii=False))
        except (OSError,RuntimeError,ValueError,KeyError) as error:
            return TriggerResponse(success=False,message=json.dumps(dict(code='CATALOG_UNAVAILABLE',error=str(error))))

    def goal(self, handle):
        msg=handle.get_goal()
        goal={key:getattr(msg,key) for key in msg.__slots__}
        try:
            code = goal['block_id']
            site = Path(__file__).resolve().parents[5]
            _, routes = current_routes(site)
            require_current(routes, code, goal['expected_profile_revision'])
            resolve(goal)
        except (ValueError, PermissionError, OSError, KeyError) as error:
            handle.set_rejected(RunBlockResult(block_id=msg.block_id,code=str(error),
                                               terminal_state='REJECTED_NO_DISPATCH'))
            return
        with self.lock:
            if self.active is not None:
                handle.set_rejected(RunBlockResult(block_id=msg.block_id,code='BUSY',
                                                   terminal_state='REJECTED_NO_DISPATCH'))
                return
            cancel=threading.Event()
            self.active=(handle.get_goal_id().id,cancel)
            handle.set_accepted()
            threading.Thread(target=self.work,args=(handle,goal,cancel),daemon=False).start()

    def cancel(self, handle):
        with self.lock:
            if self.active and self.active[0]==handle.get_goal_id().id:
                self.active[1].set()

    def work(self, handle, goal, cancel):
        try:
            result=run(goal,lambda method,*args:backend_call(self.url,method,*args),
                       cancelled=lambda:cancel.is_set() or rospy.is_shutdown(),
                       feedback=lambda row:self.publish_feedback(handle,goal['block_id'],row))
            msg=RunBlockResult(success=result['success'],block_id=goal['block_id'],
                 code=result.get('code',''), terminal_state=result['terminal_state'],
                 run_id=result.get('run_id',''),payload_state=result.get('payload_state','UNKNOWN'),
                 payload_session_id=result.get('payload_session_id',''),
                 transport_handoff_ready=False,evidence_uri=result.get('evidence_uri',''),
                 details_json=json.dumps(result,ensure_ascii=False))
            if msg.success:
                handle.set_succeeded(msg)
            elif msg.terminal_state=='STOPPED':
                handle.set_canceled(msg)
            else:
                handle.set_aborted(msg)
        finally:
            with self.lock:
                self.active=None


if __name__=='__main__':
    rospy.init_node('ares_r_slot_blocks')
    Node()
    rospy.spin()
