import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ares_r.adapters.amr_http import AmrHttpBase
from ares_r.motion.base_motion_control import control
from ares_r.motion.base_motion_lock import BaseMotionLock


class BaseMotionLockTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lock = BaseMotionLock(self.root)
        self.config = {'base_url':'http://amr.test/openapi'}
        self.adapter = AmrHttpBase(self.config,motion_lock=self.lock)

    def test_persistent_guard_blocks_these_three_endpoints_and_leaves_stop_available(self):
        with patch.object(self.adapter,'_send',return_value={'timestamp':1}) as sender:
            self.lock.lock_and_stop(self.adapter.stop)
        sender.assert_called_once_with('GET','/control/stop',None,None)
        restarted = AmrHttpBase(self.config,motion_lock=BaseMotionLock(self.root))
        with patch.object(restarted,'_send') as sender:
            for method,path in [('POST','/control/move/position'),('POST','/control/move/relative'),('GET','/task/run')]:
                with self.assertRaisesRegex(RuntimeError,'BASE_MOTION_LOCKED'):
                    restarted._request(method,path)
            sender.assert_not_called()
            restarted._request('GET','/robot/status')
            restarted.stop()
            self.assertEqual([x.args[1] for x in sender.call_args_list],['/robot/status','/control/stop'])

    def test_stop_failure_keeps_lock_and_repeated_lock_invalidates_old_unlock(self):
        def fail():
            raise TimeoutError('no controller response')
        first = self.lock.lock_and_stop(fail)
        self.assertEqual(first['stop_result'],'UNCONFIRMED')
        self.assertTrue(BaseMotionLock(self.root).status()['locked'])
        second = self.lock.lock_and_stop(lambda:{'timestamp':1})
        with self.assertRaisesRegex(RuntimeError,'BASE_MOTION_LOCK_CHANGED_REFRESH'):
            self.lock.unlock(first['revision'],lambda:None)
        self.assertTrue(self.lock.status()['locked'])
        unlocked = self.lock.unlock(second['revision'],lambda:None)
        self.assertFalse(unlocked['locked'])

    def test_corrupt_lock_rejects_movement(self):
        self.lock.path.parent.mkdir(parents=True)
        self.lock.path.write_text('{')
        with self.assertRaisesRegex(RuntimeError,'BASE_MOTION_LOCK_STATE_UNREADABLE'):
            with self.lock.motion_request():
                self.fail('unexpected motion permit')

    def test_canonical_unlock_checks_confirmation_busy_and_controller_state(self):
        roundtrip = SimpleNamespace(_running=lambda meta:False,_meta=lambda:{})
        backend = SimpleNamespace(root=self.root,dispatcher=SimpleNamespace(config={'base':self.config}),
                                  _physical_guard=threading.Lock(),_base_running=False,_physical_process=None,
                                  _console=lambda:SimpleNamespace(active=lambda:False),roundtrip=roundtrip,
                                  physical_status=lambda:{'state':'IDLE'})
        responses = []
        def send(_, method, path, query, body):
            responses.append(path)
            if path=='/control/stop':
                return {'timestamp':1}
            return {'state':{'current':{'state':controller_state}}}
        controller_state = 'IDLE'
        with patch.object(AmrHttpBase,'_send',send):
            initial = control(backend)
            self.assertFalse(initial['lock']['locked'])
            self.assertEqual(responses,['/robot/status'])
            locked = control(backend,dict(operation='lock',authorization='LOCK BASE MOTION'))
            self.assertTrue(locked['lock']['locked'])
            self.assertEqual(locked['lock']['stop_result'],'CONTROLLER_REPLIED')
            action = dict(operation='unlock',authorization='UNLOCK BASE MOTION',
                          expected_revision=locked['lock']['revision'])
            with self.assertRaisesRegex(PermissionError,'BASE_UNLOCK_CONFIRMATION_REQUIRED'):
                control(backend,action)
            action['onsite_confirmed'] = True
            backend._base_running = True
            with self.assertRaisesRegex(RuntimeError,'BASE_UNLOCK_TASK_ACTIVE'):
                control(backend,action)
            backend._base_running = False
            controller_state = 'MOVING'
            with self.assertRaisesRegex(RuntimeError,'BASE_UNLOCK_CONTROLLER_NOT_IDLE'):
                control(backend,action)
            controller_state = 'IDLE'
            self.assertFalse(control(backend,action)['lock']['locked'])
            self.assertEqual(responses.count('/control/stop'),1)
            self.assertTrue(all(x in ('/control/stop','/robot/status') for x in responses))

    def test_lock_waits_for_in_flight_http_submission_before_stop(self):
        entered, release, completed = (threading.Event() for _ in range(3))
        order = []

        def start():
            with self.lock.motion_request():
                order.append('admitted')
                entered.set()
                if release.wait(5):
                    order.append('sent')
        def lock():
            self.lock.lock_and_stop(lambda: order.append('stop') or {'timestamp':1})
            completed.set()

        running = threading.Thread(target=start)
        locking = threading.Thread(target=lock)
        running.start()
        self.assertTrue(entered.wait(2))
        locking.start()
        self.assertFalse(completed.wait(0.1))
        release.set()
        running.join(2)
        locking.join(2)
        self.assertTrue(completed.is_set())
        self.assertEqual(order,['admitted','sent','stop'])
        self.assertTrue(self.lock.status()['locked'])


if __name__=='__main__':
    unittest.main()
