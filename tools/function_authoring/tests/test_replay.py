"""Meaningful offline regression tests; no hardware dependencies or entrypoints."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
KIT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('handover_replay_test_module', KIT / 'replay.py')
REPLAY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REPLAY)


def source_repository():
    explicit = os.environ.get('ARES_REPLAY_SOURCE_REPO')
    candidates = [Path(explicit)] if explicit else [ROOT, Path.cwd()]
    for candidate in candidates:
        if (candidate / REPLAY.BLOCKS / 'blocks/runner.py').is_file():
            return candidate
    raise RuntimeError('Set ARES_REPLAY_SOURCE_REPO to the read-only ARES-R repository')


class OfflineReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        source = source_repository()
        files = [REPLAY.BLOCKS / 'blocks' / (name + '.py') for name in REPLAY.MODULES]
        files += [REPLAY.BLOCKS / 'block_registry.json']
        files += [REPLAY.L04 / name for name in ('MANIFEST.json',) + REPLAY.ARCHIVE_FILES]
        for relative in files:
            target = self.repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / relative, target)

    def tearDown(self):
        self.tmp.cleanup()

    def run_suite(self):
        return REPLAY.run_suite(self.repo)

    def test_existing_contracts_and_real_archive_pass_without_claiming_motion(self):
        result = self.run_suite()
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(result['counts'], {'PASS': 14, 'FAIL': 0, 'MISSING': 0})
        self.assertFalse(result['physical_execution'])
        self.assertFalse(result['ros_transport_tested'])
        self.assertFalse(result['commissioning_inferred'])
        synthetic = [c for c in result['cases'] if c['evidence_kind'] == REPLAY.SYNTHETIC]
        archived = [c for c in result['cases'] if c['evidence_kind'] == REPLAY.ARCHIVED]
        self.assertEqual(len(synthetic), 11)
        self.assertEqual(len(archived), 3)
        self.assertFalse(archived[0]['detail']['runtime_parameter_sha_recorded'])

    def test_deterministic_synthetic_clock_and_no_random_ids_in_report(self):
        self.assertEqual(self.run_suite(), self.run_suite())

    def test_network_and_subprocess_are_not_used(self):
        with mock.patch.object(socket, 'socket', side_effect=AssertionError('NETWORK_FORBIDDEN')), \
             mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('SUBPROCESS_FORBIDDEN')):
            self.assertEqual(self.run_suite()['status'], 'PASS')

    def test_source_tree_is_unchanged_including_no_bytecode(self):
        def digest():
            return {p.relative_to(self.repo).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in self.repo.rglob('*') if p.is_file()}
        before = digest()
        self.run_suite()
        self.assertEqual(digest(), before)

    def test_missing_archive_is_not_a_pass(self):
        (self.repo / REPLAY.L04 / 'evidence/01-dmp-place/release.json').unlink()
        result = self.run_suite()
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['counts']['MISSING'], 3)
        for case in result['cases']:
            if case['evidence_kind'] == REPLAY.ARCHIVED:
                self.assertEqual(case['status'], 'MISSING')

    def test_corrupted_archive_hash_is_rejected(self):
        path = self.repo / REPLAY.L04 / 'evidence/01-dmp-place/release.json'
        path.write_bytes(path.read_bytes() + b'\n')
        result = self.run_suite()
        self.assertEqual(result['status'], 'FAIL')
        self.assertTrue(all(c.get('error') == 'ARCHIVE_HASH_MISMATCH'
                            for c in result['cases'] if c['evidence_kind'] == REPLAY.ARCHIVED))

    def test_release_and_retreat_mutations_hit_existing_validator(self):
        result = self.run_suite()
        by_id = {c['case_id']: c for c in result['cases']}
        self.assertEqual(by_id['l04_tampered_release_rejected']['detail']['code'], 'RELEASE_READBACK_NOT_PROVEN')
        self.assertEqual(by_id['l04_tampered_retreat_rejected']['detail']['code'], 'RETREAT_DISPLACEMENT_NOT_PROVEN')
        self.assertEqual(by_id['release_then_retreat_failure']['detail']['payload_state'], 'RELEASED_CONFIRMED')
        self.assertEqual(by_id['unconfirmed_stop_is_uncertain']['detail']['terminal_state'], 'UNCERTAIN')
        self.assertEqual(by_id['duplicate_request_one_effect']['detail']['effect_count'], 1)

    def test_new_top_level_production_import_fails_before_execution(self):
        path = self.repo / REPLAY.BLOCKS / 'blocks/runner.py'
        path.write_text('import socket\n' + path.read_text())
        result = self.run_suite()
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('REVIEWED_SOURCE_HASH_MISMATCH', result['cases'][0]['error'])

    def test_stale_proof_and_restart_are_never_live_recovery(self):
        result = self.run_suite()
        cases = {row['case_id']: row for row in result['cases']}
        self.assertEqual(cases['stale_stage_evidence_rejected']['detail']['code'], 'STALE_STAGE_EVIDENCE:VERIFY_AFTER_LIFT')
        restart = cases['restart_marks_uncertain_without_retry']['detail']
        self.assertEqual(restart['state'], 'UNCERTAIN')
        self.assertFalse(restart['live_recovery_performed'])
        self.assertFalse(restart['repeated_effect'])
        self.assertFalse(result['live_recovery_performed'])

    def test_report_contains_exact_reviewed_source_hashes(self):
        proof = self.run_suite()['source_verification']
        self.assertTrue(proof['verified'])
        self.assertEqual(proof['observed_sha256'], REPLAY.PINNED_SOURCE_SHA256)

    def test_decorator_side_effect_is_rejected_by_hash_before_import(self):
        path = self.repo / REPLAY.BLOCKS / 'blocks/runner.py'
        sentinel = self.repo / 'decorator-ran'
        path.write_text(path.read_text() + '\n@(__import__("pathlib").Path(' + repr(str(sentinel)) + ').write_text("bad"))\ndef unsafe(): pass\n')
        result = self.run_suite()
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('REVIEWED_SOURCE_HASH_MISMATCH', result['cases'][0]['error'])
        self.assertFalse(sentinel.exists())

    def test_symlink_module_is_rejected_even_with_identical_contents(self):
        path = self.repo / REPLAY.BLOCKS / 'blocks/runner.py'
        moved = self.repo / 'copy.py'
        path.rename(moved)
        path.symlink_to(moved)
        result = self.run_suite()
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('SOURCE_SYMLINK_FORBIDDEN', result['cases'][0]['error'])

    def test_symlink_profile_is_rejected(self):
        path = self.repo / REPLAY.L04 / 'parameters.json'
        moved = self.repo / 'copied-profile.json'
        path.rename(moved)
        path.symlink_to(moved)
        result = self.run_suite()
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('SOURCE_SYMLINK_FORBIDDEN', result['cases'][0]['error'])

    def test_symlink_archive_is_rejected(self):
        path = self.repo / REPLAY.L04 / 'evidence/01-dmp-place/release.json'
        moved = self.repo / 'release-copy.json'
        path.rename(moved)
        path.symlink_to(moved)
        result = self.run_suite()
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('SOURCE_SYMLINK_FORBIDDEN', result['cases'][-1]['error'])

    def test_registry_path_escape_cannot_change_pinned_registry(self):
        path = self.repo / REPLAY.BLOCKS / 'block_registry.json'
        data = json.loads(path.read_text())
        row = next(row for row in data['blocks'] if row['block_id'] == 'place.scale.sieve.v1')
        row['profile_source'] = '../outside/parameters.json'
        path.write_text(json.dumps(data))
        result = self.run_suite()
        self.assertEqual(result['status'], 'FAIL')
        self.assertIn('REVIEWED_SOURCE_HASH_MISMATCH', result['cases'][0]['error'])
        with self.assertRaisesRegex(ValueError, 'SOURCE_PATH_ESCAPE'):
            REPLAY._contained_path(self.repo, row['profile_source'])

    def test_missing_manifest_is_not_pass(self):
        (self.repo / REPLAY.L04 / 'MANIFEST.json').unlink()
        result = self.run_suite()
        self.assertEqual(result['status'], 'INCOMPLETE')
        self.assertEqual(result['counts']['MISSING'], 3)

    def test_parameter_source_change_fails_contract_preparation(self):
        path = self.repo / REPLAY.L04 / 'parameters.json'
        path.write_bytes(path.read_bytes() + b'\n')
        result = self.run_suite()
        case = next(c for c in result['cases'] if c['case_id'] == 'changed_profile_hash')
        self.assertEqual(case['status'], 'FAIL')
        self.assertIn('PROFILE_SHA_MISMATCH', case['error'])


if __name__ == '__main__':
    unittest.main()
