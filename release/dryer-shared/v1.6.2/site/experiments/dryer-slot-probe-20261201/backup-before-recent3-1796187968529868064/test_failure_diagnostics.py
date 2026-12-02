"""Hardware-free regression for failure evidence and preservation of first error."""
import json
from pathlib import Path
import sys
import tempfile
import types
from unittest.mock import patch
stub = types.ModuleType('pregrasp')
stub.EpicClient = object
stub.detection_dict = lambda x: x
stub.transform_xyz_rpy = lambda *args: None
sys.modules['pregrasp'] = stub
import dryer_actions as a

with tempfile.TemporaryDirectory() as tmp, patch.object(a, 'ROOT', Path(tmp)), patch.object(a, 'check_native'), patch.object(a, 'scan_slot', side_effect=RuntimeError('controller health failed, errcode=983072')):
    try:
        a.run_fetch(types.SimpleNamespace(slot=5, execute=True, check_runtime=False))
        raise AssertionError('failure swallowed')
    except RuntimeError:
        result = json.loads(next(Path(tmp).rglob('result.json')).read_text())
        assert result['stage'] == 'SCAN_ID3'
        assert result['controller_error_code'] == 983072
        assert result['controller_error_hex'] == '0xf0020'

calls = []
def rpc(method, *args):
    calls.append(method)
    raise RuntimeError('original dispatch error' if len(calls) == 1 else 'secondary status error')
with patch.object(a, 'rpc', rpc):
    try:
        a.execute_prepared(dict(plan_id='test', manifest_hash='test'))
        raise AssertionError('failure swallowed')
    except RuntimeError as error:
        assert str(error) == 'original dispatch error'
assert calls == ['manual_pose_execute', 'physical_status']
print('PASS: structured failure record; original failure preserved; no restart')
