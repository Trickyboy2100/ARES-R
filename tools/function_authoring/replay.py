"""Offline handover checks using existing contract code, never a motion runtime.

The synthetic adapter reports deterministic evidence only. Archived verification
reuses canonical.verify_place_result; it does not replay motor commands or infer
commissioning. All databases and deliberately altered evidence live in tempdirs.
"""
from contextlib import contextmanager
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types

SYNTHETIC = 'SYNTHETIC_CONTRACT_REPLAY'
ARCHIVED = 'ARCHIVED_EVIDENCE_VERIFICATION'
BLOCKS = Path('release/ros1-business-blocks')
L04 = BLOCKS / 'site-20261113-L04'
MODULES = ('contracts', 'runner', 'replay_jobs', 'canonical')
# Reviewed code only. A different source requires a deliberate offline review,
# not automatic acceptance of a new hash or another installed blocks package.
PINNED_SOURCE_SHA256 = {
    'release/ros1-business-blocks/blocks/contracts.py': '1973a8a506e46c475e7611c88f84aedaec1a128a6846775c9e21ce1b1f1e7a6b',
    'release/ros1-business-blocks/blocks/runner.py': '68ad574ca8197122c7324b807306b7d68d24f54a834d69aea04ea44af3ac1f98',
    'release/ros1-business-blocks/blocks/replay_jobs.py': 'a4ded64383ca2457086f8015a11d1c0eb670e73690b6b52997d0488b9293304f',
    'release/ros1-business-blocks/blocks/canonical.py': 'a8c861155a7a86eda77f1ecce566af1dcc216a8da5d693b22868af984e90a94f',
    'release/ros1-business-blocks/block_registry.json': '512b03a6134847e49f139be0190b48df5e474d6f6758687df916f2b4319eb833',
}
ALLOWED_IMPORTS = {'hashlib', 'importlib', 'inspect', 'json', 'math', 'pathlib',
                   'sqlite3', 'sys', 'time', 'uuid'}
ARCHIVE_FILES = (
    'parameters.json', 'evidence/summary.json', 'evidence/result.json',
    'evidence/01-dmp-place/release.json',
    'evidence/01-dmp-place/retreat-check.json',
    'evidence/02-return-center/center-check.json',
)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _contained_path(repo, relative):
    relative = Path(relative)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('SOURCE_PATH_ESCAPE:' + str(relative))
    candidate = repo
    for part in relative.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError('SOURCE_SYMLINK_FORBIDDEN:' + str(relative))
    try:
        candidate.resolve().relative_to(repo.resolve())
    except ValueError:
        raise ValueError('SOURCE_PATH_ESCAPE:' + str(relative))
    return candidate


def _verify_source(repo, verification):
    verification['verified'] = False
    contents = {}
    for relative, expected in PINNED_SOURCE_SHA256.items():
        path = _contained_path(repo, relative)
        data = path.read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        verification['observed_sha256'][relative] = actual
        if actual != expected:
            raise ValueError('REVIEWED_SOURCE_HASH_MISMATCH:' + relative)
        contents[relative] = data
    # Pinned registry paths are still checked independently before any prepare
    # helper is allowed to read them. No profile path may leave the source root.
    registry = json.loads(contents[str(BLOCKS / 'block_registry.json')])
    for row in registry['blocks']:
        if row.get('profile_source'):
            _contained_path(repo, row['profile_source'])
    verification['verified'] = True
    return contents


@contextmanager
def _offline_modules(repo, contents):
    """Load four pure modules under a private name, without package __init__.

    Exact reviewed hashes are checked before loading. AST inspection is an
    additional diagnostic, not a sandbox or substitute for the source pins. Runtime helper functions inside canonical are never
    invoked; only verify_place_result is called.
    """
    root = repo / BLOCKS / 'blocks'
    name = '_ares_handover_replay_' + hashlib.sha256(str(repo).encode()).hexdigest()[:12]
    if any(key == name or key.startswith(name + '.') for key in sys.modules):
        raise RuntimeError('OFFLINE_MODULE_NAMESPACE_BUSY')
    package = types.ModuleType(name)
    package.__path__ = [str(root)]
    sys.modules[name] = package
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    loaded = {}
    try:
        for module_name in MODULES:
            path = _contained_path(repo, BLOCKS / 'blocks' / (module_name + '.py'))
            source = contents[str(BLOCKS / 'blocks' / (module_name + '.py'))].decode('utf-8')
            tree = ast.parse(source)
            for node in tree.body:
                if isinstance(node, ast.Import):
                    if any(alias.name.split('.')[0] not in ALLOWED_IMPORTS for alias in node.names):
                        raise RuntimeError('UNEXPECTED_OFFLINE_IMPORT:' + module_name)
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        if node.module != 'contracts':
                            raise RuntimeError('UNEXPECTED_RELATIVE_IMPORT:' + module_name)
                    elif (node.module or '').split('.')[0] not in ALLOWED_IMPORTS:
                        raise RuntimeError('UNEXPECTED_OFFLINE_IMPORT:' + module_name)
                elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    pass
                elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    pass
                elif isinstance(node, ast.Assign):
                    # Existing pure module constants are ROOT, PICK and PLACE.
                    targets = [target.id for target in node.targets if isinstance(target, ast.Name)]
                    if len(targets) != len(node.targets) or any(x not in ('ROOT', 'PICK', 'PLACE') for x in targets):
                        raise RuntimeError('UNEXPECTED_MODULE_ASSIGNMENT:' + module_name)
                else:
                    raise RuntimeError('UNEXPECTED_MODULE_SIDE_EFFECT:' + module_name)
            spec = importlib.util.spec_from_file_location(name + '.' + module_name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            # Compile the exact bytes just hashed; do not reopen source through
            # a loader, which could race with a changed working file.
            exec(compile(source, str(path), 'exec'), module.__dict__)
            loaded[module_name] = module
        yield loaded
    finally:
        sys.dont_write_bytecode = previous
        for key in list(sys.modules):
            if key == name or key.startswith(name + '.'):
                del sys.modules[key]


class FakeClock:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value

    def advance(self):
        self.value += 0.125
        return self.value


class EvidenceAdapter:
    mode = 'OFFLINE'

    def __init__(self, clock, *, failure=None, stale=None, tool='tool3', geometry='geometry-v1', stop=True):
        self.clock = clock
        self.failure = failure
        self.stale = stale
        self.tool = tool
        self.geometry = geometry
        self.stop_result = stop
        self.calls = []
        self.stop_calls = 0

    def stage(self, stage, **kwargs):
        self.calls.append(stage)
        return dict(verified=stage != self.failure,
                    observed_monotonic_s=self.clock.advance() - (10 if self.stale == stage else 0), object_type='sieve',
                    tool_revision=self.tool, geometry_revision=self.geometry)

    def stop(self):
        self.stop_calls += 1
        return self.stop_result


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _rejected(fn, message):
    try:
        fn()
    except ValueError as exc:
        _require(message in str(exc), 'unexpected rejection: ' + str(exc))
        return str(exc)
    raise AssertionError('expected rejection: ' + message)


def _record(cases, case_id, kind, fn):
    try:
        detail = fn()
        cases.append(dict(case_id=case_id, evidence_kind=kind, status='PASS',
                          physical_execution=False, detail=detail))
    except FileNotFoundError as exc:
        cases.append(dict(case_id=case_id, evidence_kind=kind, status='MISSING',
                          physical_execution=False, missing_files=[str(exc.filename)]))
    except Exception as exc:
        cases.append(dict(case_id=case_id, evidence_kind=kind, status='FAIL',
                          physical_execution=False, error=type(exc).__name__ + ': ' + str(exc)))


def _synthetic(cases, modules, temporary, repo):
    contracts, runner, jobs = (modules[key] for key in ('contracts', 'runner', 'replay_jobs'))
    clock = FakeClock()
    sessions = runner.PayloadSessions(temporary / 'payloads.sqlite')
    store = jobs.ReplayJobs(temporary / 'jobs.sqlite')
    pick_plan = dict(stages=list(contracts.PICK))
    place_plan = dict(stages=list(contracts.PLACE) + ['CENTER'])

    def pick():
        adapter = EvidenceAdapter(clock)
        result = runner.BlockRunner(adapter, sessions, clock=clock).run(pick_plan)
        _require(result['success'], 'synthetic pick failed')
        return result

    def full_cycle():
        held = pick()
        adapter = EvidenceAdapter(clock)
        placed = runner.BlockRunner(adapter, sessions, clock=clock).run(
            place_plan, payload_session_id=held['payload_session_id'])
        _require(placed['success'], 'synthetic place failed')
        _require(placed['payload_session_id'] == held['payload_session_id'], 'session replaced')
        _require(sessions.get(held['payload_session_id'])['state'] == 'RELEASED_CONFIRMED', 'not released')
        _require(adapter.calls[-2:] == ['RETREAT_CLEAR', 'CENTER'], 'exit order')
        return dict(same_payload=True, terminal_state=placed['terminal_state'],
                    payload_state=placed['payload_state'], stages=adapter.calls,
                    synthetic_elapsed_s=placed['events'][-1]['elapsed_s'])

    def mismatch(field):
        held = pick()
        kwargs = {'tool': 'changed-tool'} if field == 'tool' else {'geometry': 'changed-geometry'}
        adapter = EvidenceAdapter(clock, **kwargs)
        result = runner.BlockRunner(adapter, sessions, clock=clock).run(
            place_plan, payload_session_id=held['payload_session_id'])
        _require(not result['success'] and result['code'] == 'PAYLOAD_BINDING_CHANGED', 'binding accepted')
        _require(adapter.calls == ['VERIFY_PAYLOAD'], 'continued after binding failure')
        return dict(code=result['code'], stages=adapter.calls)

    def retreat_failure():
        held = pick()
        adapter = EvidenceAdapter(clock, failure='RETREAT_CLEAR')
        result = runner.BlockRunner(adapter, sessions, clock=clock).run(
            place_plan, payload_session_id=held['payload_session_id'])
        _require(not result['success'], 'failed retreat counted complete')
        _require(result['payload_state'] == 'RELEASED_CONFIRMED', 'release fact lost')
        _require('CENTER' not in adapter.calls, 'center dispatched after failed retreat')
        return dict(terminal_state=result['terminal_state'], payload_state=result['payload_state'], stages=adapter.calls)

    def unknown_stop():
        held = pick()
        adapter = EvidenceAdapter(clock, stop=False)
        result = runner.BlockRunner(adapter, sessions, clock=clock).run(
            place_plan, payload_session_id=held['payload_session_id'],
            cancelled=lambda: bool(adapter.calls))
        _require(result['terminal_state'] == 'UNCERTAIN', 'unconfirmed stop counted stopped')
        _require(sessions.get(held['payload_session_id'])['state'] == 'UNCERTAIN', 'payload certainty fabricated')
        _require(adapter.calls == ['VERIFY_PAYLOAD'], 'continued after cancellation')
        return dict(terminal_state=result['terminal_state'], stop_calls=adapter.stop_calls, stages=adapter.calls)

    def stale_evidence():
        adapter = EvidenceAdapter(clock, stale='VERIFY_AFTER_LIFT')
        result = runner.BlockRunner(adapter, sessions, clock=clock).run(pick_plan)
        _require(not result['success'] and result['code'] == 'STALE_STAGE_EVIDENCE:VERIFY_AFTER_LIFT', 'stale verification accepted')
        _require(result['payload_session_id'] == '', 'stale proof created held session')
        return dict(code=result['code'], payload_session_created=False, stages=adapter.calls)

    def duplicate():
        goal = dict(request_id='synthetic-request-001', block_id='pick.scale.sieve.v1', config_digest='config-v1')
        first = store.start(goal)
        effects = []
        if first['new_job']:
            effects.append(pick()['terminal_state'])
        duplicate_start = store.start(goal)
        if duplicate_start['new_job']:
            effects.append(pick()['terminal_state'])
        store.finish(first['run_id'], 'SUCCEEDED', {'synthetic_effect_count': len(effects)})
        again = store.start(goal)
        _require(len(effects) == 1 and not again['new_job'], 'duplicate repeated effect')
        _require(first['run_id'] == duplicate_start['run_id'] == again['run_id'], 'run id changed')
        return dict(effect_count=len(effects), same_run_id=True, terminal_state=again['state'])

    def conflicting_config():
        original = dict(request_id='synthetic-request-001', block_id='pick.scale.sieve.v1', config_digest='config-v1')
        changed = dict(original, config_digest='config-v2')
        code = _rejected(lambda: store.start(changed), 'REQUEST_ID_CONFLICT')
        return dict(code=code, config_change_detected=True)

    def restart_uncertain():
        separate = jobs.ReplayJobs(temporary / 'restart-jobs.sqlite')
        try:
            goal = dict(request_id='synthetic-restart-001', block_id='pick.scale.sieve.v1')
            started = separate.start(goal)
            separate.cancel(started['run_id'], stop_confirmed=False)
            separate.close()
            separate = jobs.ReplayJobs(temporary / 'restart-jobs.sqlite')
            separate.recover_restart()
            existing = separate.start(goal)
            _require(existing['state'] == 'UNCERTAIN' and not existing['new_job'], 'restart created a retry')
            code = _rejected(lambda: separate.start(dict(request_id='synthetic-restart-002')), 'BUSY_OR_RECOVERY_REQUIRED')
            return dict(state=existing['state'], same_run_id=existing['run_id'] == started['run_id'],
                        blocked_new_request=code, live_recovery_performed=False, repeated_effect=False)
        finally:
            separate.close()

    def config_file_change():
        row = contracts.resolve('place.scale.sieve.v1')
        profile = _contained_path(repo, row['profile_source'])
        _require(_sha(_contained_path(repo, BLOCKS / 'block_registry.json')) == PINNED_SOURCE_SHA256[str(BLOCKS / 'block_registry.json')], 'registry changed during suite')
        baseline = contracts.prepare(row['block_id'], row['profile_revision'], repo, return_center=True)
        shadow = temporary / 'changed-config'
        dest = shadow / row['profile_source']
        dest.parent.mkdir(parents=True)
        dest.write_bytes(profile.read_bytes() + b'\n')
        code = _rejected(lambda: contracts.prepare(row['block_id'], row['profile_revision'], shadow), 'PROFILE_SHA_MISMATCH')
        return dict(code=code, baseline_profile_sha256=baseline['profile_sha256'])

    def order_proof():
        evidence = [dict(stage=stage, verified=True) for stage in contracts.PICK]
        evidence[-1]['payload_session_id'] = 'synthetic-payload'
        _require(contracts.replay(pick_plan, evidence)['success'], 'valid order rejected')
        evidence[1], evidence[2] = evidence[2], evidence[1]
        result = contracts.replay(pick_plan, evidence)
        _require(not result['success'] and result['code'] == 'MISSING_OR_OUT_OF_ORDER_EVIDENCE', 'reordered proof accepted')
        return dict(code=result['code'])

    try:
        for case_id, fn in (
            ('pick_then_place_same_payload', full_cycle),
            ('tool_revision_mismatch', lambda: mismatch('tool')),
            ('geometry_revision_mismatch', lambda: mismatch('geometry')),
            ('release_then_retreat_failure', retreat_failure),
            ('unconfirmed_stop_is_uncertain', unknown_stop),
            ('stale_stage_evidence_rejected', stale_evidence),
            ('duplicate_request_one_effect', duplicate),
            ('same_request_changed_config', conflicting_config),
            ('restart_marks_uncertain_without_retry', restart_uncertain),
            ('changed_profile_hash', config_file_change),
            ('out_of_order_stage_evidence', order_proof),
        ):
            _record(cases, case_id, SYNTHETIC, fn)
    finally:
        sessions.close()
        store.close()


def _archived(cases, modules, temporary, repo):
    source = _contained_path(repo, L04)
    required = ('MANIFEST.json',) + ARCHIVE_FILES
    checked = {name: _contained_path(repo, L04 / name) for name in required}
    missing = [name for name in required if not checked[name].is_file()]
    archive_case_ids = ('l04_saved_release_retreat_center', 'l04_tampered_release_rejected', 'l04_tampered_retreat_rejected')
    if missing:
        for case_id in archive_case_ids:
            cases.append(dict(case_id=case_id, evidence_kind=ARCHIVED, status='MISSING',
                              physical_execution=False, missing_files=missing))
        return
    manifest = json.loads((source / 'MANIFEST.json').read_text())
    hashes = {name: _sha(source / name) for name in ARCHIVE_FILES}
    mismatch = [name for name, actual in hashes.items() if manifest.get('files', {}).get(name) != actual]
    if mismatch:
        for case_id in archive_case_ids:
            cases.append(dict(case_id=case_id, evidence_kind=ARCHIVED, status='FAIL',
                              physical_execution=False, error='ARCHIVE_HASH_MISMATCH', files=mismatch))
        return
    params = json.loads((source / 'parameters.json').read_text())
    summary = json.loads((source / 'evidence/summary.json').read_text())
    verify = modules['canonical'].verify_place_result

    def valid():
        proof = verify(source / 'evidence/01-dmp-place', params, summary['place'])
        center = json.loads((source / 'evidence/02-return-center/center-check.json').read_text())
        final = json.loads((source / 'evidence/result.json').read_text())
        _require(center['passed'] is True and 0 <= center['position_error_m'] < .003
                 and 0 <= center['orientation_error_deg'] < 3, 'saved center proof failed')
        _require(final['result'] == 'PLACE_CENTER_COMPLETE', 'saved final result mismatch')
        _require(all(value is None for value in final.get('overrides', {}).values()), 'saved overrides present')
        return dict(terminal_state=proof['terminal_state'], payload_state=proof['payload_state'],
                    archive_run_id=manifest['run_id'], verified_file_sha256=hashes,
                    runtime_parameter_sha_recorded=manifest.get('runtime_parameter_sha_recorded'),
                    limitation='Current archived parameter hashes are verified; the original run did not freeze its parameter SHA. No new physical or ROS acceptance is inferred.')

    def tampered(name):
        target = temporary / ('tampered-' + name)
        target.mkdir()
        for filename in ('release.json', 'retreat-check.json'):
            shutil.copyfile(source / 'evidence/01-dmp-place' / filename, target / filename)
        if name == 'release':
            row = json.loads((target / 'release.json').read_text())
            row['readback_raw'] = None
            (target / 'release.json').write_text(json.dumps(row))
            expected = 'RELEASE_READBACK_NOT_PROVEN'
        else:
            row = json.loads((target / 'retreat-check.json').read_text())
            row['delta_m'] = [0.0, 0.0, 0.0]
            (target / 'retreat-check.json').write_text(json.dumps(row))
            expected = 'RETREAT_DISPLACEMENT_NOT_PROVEN'
        return dict(code=_rejected(lambda: verify(target, params, summary['place']), expected),
                    altered_copy_only=True)

    _record(cases, archive_case_ids[0], ARCHIVED, valid)
    _record(cases, archive_case_ids[1], ARCHIVED, lambda: tampered('release'))
    _record(cases, archive_case_ids[2], ARCHIVED, lambda: tampered('retreat'))


def run_suite(repo: Path) -> dict:
    """Return JSON-serializable checks, with no devices, network or subprocesses."""
    incoming = Path(repo)
    repo = incoming.resolve()
    cases = []
    source_verification = dict(expected_sha256=dict(PINNED_SOURCE_SHA256), observed_sha256={}, verified=False)
    try:
        if incoming.is_symlink():
            raise ValueError('SOURCE_SYMLINK_FORBIDDEN:repository')
        contents = _verify_source(repo, source_verification)
        with tempfile.TemporaryDirectory(prefix='ares-contract-replay-') as tmp:
            with _offline_modules(repo, contents) as modules:
                _synthetic(cases, modules, Path(tmp), repo)
                _archived(cases, modules, Path(tmp), repo)
                _verify_source(repo, source_verification)
    except Exception as exc:
        cases.append(dict(case_id='suite_setup', evidence_kind=SYNTHETIC,
                          status='FAIL', physical_execution=False,
                          error=type(exc).__name__ + ': ' + str(exc)))
    counts = {state: sum(case['status'] == state for case in cases) for state in ('PASS', 'FAIL', 'MISSING')}
    status = 'FAIL' if counts['FAIL'] else ('INCOMPLETE' if counts['MISSING'] else 'PASS')
    return dict(schema_version=1, suite='ARES_EXISTING_CONTRACT_HANDOVER_V1', status=status,
                physical_execution=False, network_used=False, subprocess_used=False,
                ros_transport_tested=False, delivery_status_changed=False,
                commissioning_inferred=False, live_recovery_performed=False, counts=counts, cases=cases,
                source_verification=source_verification,
                source_modules={name: str(BLOCKS / 'blocks' / (name + '.py')) for name in MODULES})
