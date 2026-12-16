"""One read-only SDK login per D1 preparation. Never keep it through dispatch."""
from contextlib import contextmanager, ExitStack
import os
import time

import numpy as np


@contextmanager
def preparation(source, out, factory=None):
    if factory is None:
        from ares_r.motion.jaka_session import JakaMotionSession as factory
    old_wait, old_rpc = source.wait_stable, source.rpc
    session = None

    def active():
        if any((p / 'stop.request').exists() for p in (out.parent, out)):
            raise RuntimeError('STOP_REQUESTED')

    with ExitStack() as stack:
        @source.timed_stage('WAIT_STABLE')
        def wait():
            nonlocal session
            active()
            deadline = time.monotonic() + 10
            if session is None:
                os.environ.update(source.native_environment())
                session = stack.enter_context(factory(
                    source.ROOT, 'right', owner_token='DRYER_READONLY_SETTLE',
                    stop_file=out.parent/'d1-ready.stop', output=out.parent/'d1-ready-session',
                    allow_execute=False))
            # Same test as dmp_actions.wait_stable. Reset the window on every call.
            previous, stable = None, 0
            while time.monotonic() < deadline:
                active()
                state = session.snapshot('right')
                active()
                current = np.asarray(state['actual_rad'], dtype=float)
                if current.shape != (6,) or not np.isfinite(current).all():
                    raise RuntimeError('INVALID_JOINT_READBACK')
                stable = stable+1 if (previous is not None and state.get('in_position') is True
                    and np.max(np.abs(current-previous)) <= np.deg2rad(0.1)) else 0
                if stable >= 3:
                    return state
                previous = current
                time.sleep(.15)
            raise RuntimeError('Right arm has not settled')

        def rpc(method, *args):
            # Placement reads the gripper before its first joint snapshot.
            if session is not None or method != 'manual_gripper' or not args or args[0].get('operation') != 'read':
                source.wait_stable, source.rpc = old_wait, old_rpc
                stack.close()
                if method != 'operations_stop':
                    active()
            return old_rpc(method, *args)

        source.wait_stable, source.rpc = wait, rpc
        try:
            yield
        finally:
            source.wait_stable, source.rpc = old_wait, old_rpc
