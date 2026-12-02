import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock
p=Path(__file__).resolve().parents[1]/'ros/ares_r_tray_fetch/src/ares_r_tray_fetch_transport/__init__.py'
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
 def test_formal_version_uses_new_alias_and_requires_hold_proof(self):
  t=m.Transport('http://test',sleep=lambda _:None,profile='formal')
  r=dict(success=True,terminal_state='HELD_CONFIRMED',post_lift_verification_performed=False,payload_session_id='p')
  t.api=Mock(side_effect=[{'demos':[dict(alias=t.alias,parameters_sha256=t.parameters_sha)]},
       dict(self.job('SUCCEEDED',r),alias=t.alias,parameters_sha256=t.parameters_sha)])
  self.assertTrue(t.run(dict(self.goal(),capability_version='2.0'),lambda _:None,lambda:False)['success'])
  self.assertEqual(t.action,'/ares_r/aa0f0/fetch_hold')
  self.assertEqual(t.api.call_args.args[1]['alias'],'function-AA0F0-v2.0')
  self.assertEqual(m.Transport('http://test').action,'/ares_r/aa0f0_b/fetch_hold')
if __name__=='__main__':unittest.main()

class LedgerTests(unittest.TestCase):
 def test_unknown_start_survives_restart_and_never_redispatches(self):
  import tempfile
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder)/'requests.sqlite';first=m.RequestLedger(path);goal=dict(request_id='same',capability_version='1.1')
   self.assertTrue(first.claim(goal)[0]);second=m.RequestLedger(path);fresh,r=second.claim(goal)
   self.assertFalse(fresh);self.assertEqual(r['terminal_state'],'UNCERTAIN')
   with self.assertRaisesRegex(ValueError,'CONTENT_CHANGED'):second.claim(dict(goal,capability_version='1.0'))
 def test_completed_result_replays_without_motion(self):
  import tempfile
  with tempfile.TemporaryDirectory() as folder:
   ledger=m.RequestLedger(Path(folder)/'requests.sqlite');goal=dict(request_id='same');ledger.claim(goal);ledger.finish('same',dict(success=True,run_id='original'))
   fresh,result=ledger.claim(goal);self.assertFalse(fresh);self.assertTrue(result['success']);self.assertEqual(result['run_id'],'original')
