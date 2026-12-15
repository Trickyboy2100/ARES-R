"""Persistent ARES-R admission lock for outgoing AMR motion requests."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time
import uuid


class BaseMotionLock:
    def __init__(self, root=None):
        root = root or os.environ.get('ARES_R_SITE_ROOT') or Path(__file__).resolve().parents[3]
        self.path = Path(root) / 'worklog/runtime/base-motion-lock.json'

    @contextmanager
    def _exclusive(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix('.mutex').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def status(self):
        try:
            state = json.loads(self.path.read_text())
            if (not isinstance(state, dict) or type(state.get('locked')) is not bool
                    or not isinstance(state.get('revision'), str) or not state['revision']):
                raise ValueError('invalid lock state')
            return state
        except FileNotFoundError:
            return dict(locked=False, revision='initial', changed_at_unix=None)
        except (OSError, ValueError):
            return dict(locked=True, revision=None, error='BASE_MOTION_LOCK_STATE_UNREADABLE')

    def require_unlocked(self):
        state = self.status()
        if state['locked']:
            raise RuntimeError(state.get('error', 'BASE_MOTION_LOCKED'))

    @contextmanager
    def motion_request(self):
        # Serialize HTTP admission with locking. A request already handed to the
        # controller is followed by the stop request in lock_and_stop().
        with self._exclusive():
            self.require_unlocked()
            yield

    def _write(self, state):
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', dir=self.path.parent, delete=False) as out:
                temp_path = Path(out.name)
                json.dump(state, out)
                out.flush()
                os.fsync(out.fileno())
            temp_path.replace(self.path)
            descriptor = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def lock_and_stop(self, stop):
        with self._exclusive():
            state = dict(locked=True, revision=uuid.uuid4().hex,
                         changed_at_unix=time.time(), stop_result='IN_PROGRESS')
            self._write(state)
            try:
                response = stop()
                if not isinstance(response,dict) or not isinstance(response.get('timestamp'),(int,float)):
                    raise RuntimeError('BASE_STOP_RESPONSE_UNRECOGNIZED')
            except Exception as error:
                state.update(stop_result='UNCONFIRMED', stop_error=str(error))
            else:
                state.update(stop_result='CONTROLLER_REPLIED')
            self._write(state)
            return state

    def unlock(self, expected_revision, check_idle):
        with self._exclusive():
            live = self.status()
            if not live['locked'] or not live['revision'] or live['revision'] != expected_revision:
                raise RuntimeError('BASE_MOTION_LOCK_CHANGED_REFRESH')
            check_idle()
            state = dict(locked=False, revision=uuid.uuid4().hex, changed_at_unix=time.time())
            self._write(state)
            return state
