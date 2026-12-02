#!/usr/bin/env python3
import json
import threading
from pathlib import Path
import actionlib
import rospy
from ares_r_tray_fetch.msg import FetchHoldAction, FetchHoldFeedback, FetchHoldResult
from ares_r_tray_fetch_transport import Transport, RequestLedger


class Node:
    def __init__(self):
        self.lock, self.cancelled, self.owner = threading.Lock(), threading.Event(), None
        profile=rospy.get_param('~profile','legacy')
        self.transport = Transport(rospy.get_param('~base_url','http://127.0.0.1:8765'),profile=profile)
        ledger_dir='ros-aa0f0-v2' if profile=='formal' else 'ros-aa0f0-b'
        self.ledger=RequestLedger(rospy.get_param('~request_ledger',str(Path.home()/'.local/state/ares-r'/ledger_dir/'requests.sqlite')))
        self.server=actionlib.ActionServer(self.transport.action,FetchHoldAction,self.goal,self.cancel,auto_start=False)
        self.server.start()

    def goal(self, handle):
        if not self.lock.acquire(False):
            handle.set_rejected(FetchHoldResult(code='BRIDGE_BUSY')); return
        self.owner=handle; self.cancelled.clear(); handle.set_accepted()
        threading.Thread(target=self.run,args=(handle,),daemon=True).start()

    def cancel(self, handle):
        if self.owner and self.owner.get_goal_id().id==handle.get_goal_id().id:
            self.cancelled.set()

    def run(self, handle):
        try:
            goal=handle.get_goal()
            values={k:getattr(goal,k) for k in goal.__slots__}
            try:
                if not values['request_id']: raise ValueError('REQUEST_ID_REQUIRED')
                fresh,result=self.ledger.claim(values)
                if fresh:
                    result=self.transport.run(values,
                        lambda row:handle.publish_feedback(FetchHoldFeedback(**row)),self.cancelled.is_set)
                    self.ledger.finish(values['request_id'],result)
            except Exception as error:
                result=dict(success=False,code=str(error),terminal_state='UNCERTAIN',run_id='')
            reply=FetchHoldResult(**{k:result.get(k,False if k=='success' else '') for k in
                ('success','code','terminal_state','run_id','payload_session_id','evidence_uri')},details_json=json.dumps(result))
            if result['success']: handle.set_succeeded(reply)
            elif result['terminal_state']=='STOPPED': handle.set_canceled(reply)
            else: handle.set_aborted(reply)
        finally:
            self.owner=None; self.lock.release()


if __name__=='__main__':
    rospy.init_node('ares_r_aa0f0_b'); Node(); rospy.spin()
