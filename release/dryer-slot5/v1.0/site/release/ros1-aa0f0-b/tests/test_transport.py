import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock
p=Path(__file__).resolve().parents[1]/'ros/ares_r_tray_fetch/scripts/fetch_transport.py'
s=importlib.util.spec_from_file_location('fetch_transport',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class Tests(unittest.TestCase):
 def goal(self):return dict(request_id='r',capability_version='1.1',onsite_observer_confirmed=True,prepared_environment_confirmed=True,empty_hand_confirmed=True)
 def job(self,state='RUNNING',result=None):return dict(run_id='a'*32,alias=m.ALIAS,state=state,result=result,parameters_sha256=m.PARAMETERS_SHA)
 def transport(self,rows):
  t=m.Transport('http://test',sleep=lambda _:None);t.api=Mock(side_effect=rows);return t
 def catalog(self):return {'demos':[dict(alias=m.ALIAS,parameters_sha256=m.PARAMETERS_SHA)]}
 def test_success_exact_result(self):
  r=dict(success=True,terminal_state='HELD_CONFIRMED',post_lift_verification_performed=False,payload_session_id='payload')
  t=self.transport([self.catalog(),self.job(),self.job('SUCCEEDED',r)]);out=t.run(self.goal(),lambda _:None,lambda:False)
  self.assertTrue(out['success']);self.assertEqual(t.api.call_count,3)
 def test_no_false_success_and_no_restart(self):
  t=self.transport([self.catalog(),self.job('SUCCEEDED',{'success':True})]);r=t.run(self.goal(),lambda _:None,lambda:False)
  self.assertFalse(r['success']);self.assertEqual(r['terminal_state'],'UNCERTAIN')
 def test_profile_and_confirmations_before_start(self):
  for change in [dict(capability_version='1.0'),dict(empty_hand_confirmed=False)]:
   t=self.transport([]);r=t.run(dict(self.goal(),**change),lambda _:None,lambda:False)
   self.assertEqual(r['terminal_state'],'REJECTED_NO_DISPATCH');t.api.assert_not_called()
 def test_start_timeout_never_resubmits(self):
  t=self.transport([self.catalog(),TimeoutError('network')]);r=t.run(self.goal(),lambda _:None,lambda:False)
  self.assertEqual(r['terminal_state'],'UNCERTAIN');self.assertEqual(t.api.call_count,2)
 def test_cancellation_bound_to_exact_request_and_run(self):
  calls=iter([False,True]);t=self.transport([self.catalog(),self.job(),{},self.job('STOPPED')]);r=t.run(self.goal(),lambda _:None,lambda:next(calls))
  body=t.api.call_args_list[2].args[1];self.assertEqual(body['run_id'],'a'*32);self.assertEqual(body['request_id'],'r');self.assertEqual(body['operation'],'cancel_capability_run');self.assertFalse(r['success'])
 def test_changed_run_does_not_stop_another_task(self):
  t=self.transport([self.catalog(),dict(self.job(),run_id='b'*32),dict(self.job(),run_id='c'*32)])
  r=t.run(self.goal(),lambda _:None,lambda:False);self.assertEqual(r['terminal_state'],'UNCERTAIN')
 def test_poll_failure_recovers_without_restarting(self):
  r=dict(success=True,terminal_state='HELD_CONFIRMED',post_lift_verification_performed=False,payload_session_id='p')
  t=self.transport([self.catalog(),self.job(),OSError('temporary'),self.job('SUCCEEDED',r)])
  self.assertTrue(t.run(self.goal(),lambda _:None,lambda:False)['success']);self.assertEqual(sum(c.args[0]=='start' for c in t.api.call_args_list),1)
if __name__=='__main__':unittest.main()
