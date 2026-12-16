import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

from d1_ready import preparation


class TestPrepare(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get('D1_SCRATCH', '.'))
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)/'native-run'
        self.out.mkdir()
        self.live = False
        self.joints = [0.]*6
        self.count = 0
        self.logins = 0
        self.sleep = self.enter_patch(patch('d1_ready.time.sleep'))
        self.rpc = Mock(side_effect=self.before_rpc)
        self.wait = Mock()
        self.source = SimpleNamespace(temporal=None, ROOT=self.out.parent,
             timed_stage=lambda _: lambda f:f, native_environment=lambda:{},
             rpc=self.rpc, wait_stable=self.wait)

    def enter_patch(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def before_rpc(self, *args):
        self.assertFalse(self.live)

    def snapshot(self, arm):
        self.assertTrue(self.live)
        self.count += 1
        return dict(actual_rad=self.joints, in_position=True, n=self.count)

    def __enter__(self):
        self.live = True
        return self

    def __exit__(self, *exc):
        self.live = False

    def factory(self, root, arm, **kw):
        self.assertIs(kw['allow_execute'], False)
        self.assertEqual(arm,'right')
        self.logins += 1
        return self

    def exercise(self, place):
        with preparation(self.source,self.out,self.factory):
            if place:
                self.source.rpc('manual_gripper',dict(operation='read'))
            for n in (4,8,12):
                self.assertEqual(self.source.wait_stable()['n'],n)
            self.source.rpc('manual_pose_prepare',{'arm':'right'})
            self.assertIs(self.source.wait_stable,self.wait)
            self.assertIs(self.source.rpc,self.rpc)
        self.assertEqual(self.logins,1)
        self.assertEqual(self.sleep.call_count,9)
        self.assertFalse(self.live)

    def test_fetch(self): self.exercise(False)
    def test_place(self): self.exercise(True)

    def test_invalid_fresh_read(self):
        with self.assertRaisesRegex(RuntimeError,'INVALID_JOINT'):
            with preparation(self.source,self.out,self.factory):
                self.source.wait_stable()
                self.joints[0] = float('nan')
                self.source.wait_stable()
        self.assertFalse(self.live)
        self.rpc.assert_not_called()

    def test_cancel(self):
        with self.assertRaisesRegex(RuntimeError,'STOP_REQUESTED'):
            with preparation(self.source,self.out,self.factory):
                self.source.wait_stable()
                (self.out.parent/'stop.request').touch()
                self.source.rpc('manual_pose_prepare',{})
        self.assertFalse(self.live)
        self.rpc.assert_not_called()

    def test_not_stable(self):
        with self.assertRaisesRegex(RuntimeError,'has not settled'):
            with preparation(self.source,self.out,self.factory):
                with patch('d1_ready.time.monotonic',side_effect=[0,1,2,3,4,10]):
                    self.sleep.side_effect = lambda _: setattr(self,'joints',[self.count*.01]*6)
                    self.source.wait_stable()
        self.assertFalse(self.live)
        self.rpc.assert_not_called()


if __name__ == '__main__':
    unittest.main()
