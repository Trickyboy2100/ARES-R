import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import warnings
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from function_authoring import cli, kit


class AuthoringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        # Reading stage constants must never import or execute source code.
        contracts = ("PICK=('CAPTURE_SCENE','CLOSE','VERIFY_AFTER_LIFT','HOLD_CONFIRMED')\n"
                     "PLACE=('VERIFY_PAYLOAD','RELEASE_CONFIRMED','RETREAT_CLEAR')\n"
                     "raise RuntimeError('SOURCE_MUST_NOT_BE_IMPORTED')\n")
        self.write(kit.CONTRACTS, contracts.encode())
        self.source = "profiles/pick.json"
        self.pick = {"revision": "PICK_TEST_V1", "task_tcp_offset_frame": "BODY",
                     "task_tcp_offset_m_rad": [0, 0, 0, 0, 0, 0],
                     "pregrasp_distance_m": .055, "gripper_pregrasp_raw": 400,
                     "authorization_phrase": "PRIVATE_TEST_SENTINEL",
                     "native_sender": "/home/private/native-sender",
                     "device_password": "PRIVATE_TEST_SENTINEL"}
        self.place = {"revision": "PLACE_TEST_V1", "stages": {"dmp_place": {
            "preplace_offset_body_m": [0, -.2, .04], "descent_m": .05,
            "post_release_retreat": {"axis_body": [-1, 0, 0], "distance_m": .04}}}}
        self.write(self.source, kit.json_bytes(self.pick))
        self.write("profiles/place.json", kit.json_bytes(self.place))
        self.rows = [
            self.row("pick.scale.tray.v1", "pick", self.source, self.pick),
            self.row("place.scale.tray.v1", "place", "profiles/place.json", self.place),
            {"block_id": "utility.center.v1", "kind": "utility", "profile_revision": "NOT_BOUND"},
            {"block_id": "pick.unbound.v1", "kind": "pick", "profile_revision": "NOT_BOUND"}]
        self.write_registry()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, relative, data):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def row(self, block, kind, source, value):
        return {"block_id": block, "kind": kind, "profile_source": source,
                "profile_revision": value["revision"], "profile_sha256": kit.sha256(kit.json_bytes(value)),
                "acceptance": "HISTORICAL_ONLY", "physical_start_enabled": False}

    def write_registry(self):
        self.write(kit.REGISTRY, kit.json_bytes({"schema_version": 1, "blocks": self.rows}))

    def draft(self, block="pick.scale.tray.v1"):
        return kit.clone(self.repo, block, "customer.pick.alpha", "0.1.0")

    def archive(self, draft=None, name="package.zip"):
        path = self.root / name
        kit.build(self.repo, draft or self.draft(), path)
        return path

    def mutate_zip(self, path, edit):
        with zipfile.ZipFile(path) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        edit(members)
        other = self.root / "modified.zip"
        with zipfile.ZipFile(other, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        return other

    def test_clone_validate_build_verify_without_network_process_or_source_import(self):
        before = {str(p): p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")), \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("process")):
            self.assertEqual(len(kit.catalog(self.repo)["blocks"]), 4)
            draft = self.draft()
            result = kit.explain(self.repo, draft)
            path = self.archive(draft)
            self.assertTrue(kit.verify(self.repo, path)["verified"])
            self.assertEqual(result["physical_acceptance"], "NOT_ESTABLISHED")
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.repo.rglob("*") if p.is_file()})

    def test_zero_override_has_provenance_and_does_not_fall_back(self):
        draft = self.draft()
        draft["overrides"] = {"pregrasp_distance_m": 0, "gripper_pregrasp_raw": 0}
        result = kit.validate(self.repo, draft)
        for key in draft["overrides"]:
            self.assertEqual(result["effective_parameters"][key]["value"], 0)
            self.assertEqual(result["effective_parameters"][key]["source"], "override")

    def test_null_bool_nonfinite_wrong_length_and_unknown_rejected(self):
        bad = [{"pregrasp_distance_m": None}, {"pregrasp_distance_m": True},
               {"pregrasp_distance_m": float("nan")}, {"pregrasp_distance_m": float("inf")},
               {"pregrasp_distance_m": 10 ** 400},
               {"gripper_pregrasp_raw": 400.5}, {"task_tcp_offset_m_rad": [0] * 5},
               {"task_tcp_offset_m_rad": [0, 0, 0, None, 0, 0]},
               {"task_tcp_offset_frame": "DETECTION"}, {"execution_enabled": True},
               {"password": "secret"}, {"environment_avoidance": "OFF"}]
        for override in bad:
            with self.subTest(override=override):
                draft = self.draft()
                draft["overrides"] = override
                with self.assertRaises(kit.KitError):
                    kit.validate(self.repo, draft)

    def test_unknown_root_fields_and_execution_enable_rejected(self):
        for key, value in (("execution_enabled", True), ("lifecycle", "DELIVERED"),
                           ("onsite_authorization", True), ("schema_version", True)):
            draft = self.draft()
            draft[key] = value
            with self.subTest(key=key), self.assertRaises(kit.KitError):
                kit.validate(self.repo, draft)

    def test_ambiguous_base_and_override_offsets_require_explicit_adapter(self):
        self.pick["task_tcp_offset_m_rad_override"] = [0, 0, 0, 0, 0, 0]
        self.write(self.source, kit.json_bytes(self.pick))
        self.rows[0] = self.row("pick.scale.tray.v1", "pick", self.source, self.pick)
        self.write_registry()
        with self.assertRaisesRegex(kit.KitError, "does not guess executor precedence"):
            self.draft()

    def test_full_source_sensitive_strings_not_exported(self):
        path = self.archive()
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(set(archive.namelist()), kit.ARCHIVE_MEMBERS)
            blob = b"\n".join(archive.read(name) for name in archive.namelist())
        for forbidden in (b"PRIVATE_TEST_SENTINEL", b"/home/private", b"device_password", b"authorization_phrase"):
            self.assertNotIn(forbidden, blob)

    def test_template_raw_source_drift_rejected(self):
        draft = self.draft()
        source = self.repo / self.source
        source.write_bytes(source.read_bytes() + b" ")
        with self.assertRaisesRegex(kit.KitError, "Template source differs"):
            kit.validate(self.repo, draft)

    def test_registry_and_contract_drift_invalidate_existing_draft(self):
        draft = self.draft()
        for relative in (kit.REGISTRY, kit.CONTRACTS):
            original = (self.repo / relative).read_bytes()
            (self.repo / relative).write_bytes(original + b"\n")
            with self.subTest(source=relative), self.assertRaisesRegex(kit.KitError, "Source registry/contracts/profile changed"):
                kit.validate(self.repo, draft)
            (self.repo / relative).write_bytes(original)

    def test_no_profile_no_invented_defaults_or_utility_dispatch(self):
        for block in ("pick.unbound.v1", "utility.center.v1"):
            with self.subTest(block=block), self.assertRaises(kit.KitError):
                self.draft(block)

    def test_relative_paths_and_source_symlinks_rejected(self):
        for value in ("../secret.json", "/etc/passwd", "C:/secret", "profiles//x", "profiles/./x", "x\\y", "x/", "x\x00"):
            with self.subTest(value=value), self.assertRaises(kit.KitError):
                kit.safe_source(self.repo, value)
        outside = self.root / "outside.json"
        outside.write_bytes(kit.json_bytes(self.pick))
        (self.repo / self.source).unlink()
        (self.repo / self.source).symlink_to(outside)
        with self.assertRaisesRegex(kit.KitError, "symlinks"):
            self.draft()

    def test_source_parent_symlink_rejected(self):
        target = self.root / "external"
        target.mkdir()
        (target / "pick.json").write_bytes(kit.json_bytes(self.pick))
        self.rows[0]["profile_source"] = "linked/pick.json"
        (self.repo / "linked").symlink_to(target, target_is_directory=True)
        self.write_registry()
        with self.assertRaisesRegex(kit.KitError, "symlinks"):
            self.draft()

    def test_output_refuses_overwrite_and_symlink(self):
        path = self.root / "draft.json"
        kit.write_exclusive(path, b"original")
        with self.assertRaisesRegex(kit.KitError, "already exists"):
            kit.write_exclusive(path, b"new")
        alias = self.root / "alias.json"
        alias.symlink_to(path)
        with self.assertRaisesRegex(kit.KitError, "already exists"):
            kit.write_exclusive(alias, b"new")
        self.assertEqual(path.read_bytes(), b"original")
        package = self.archive()
        with self.assertRaisesRegex(kit.KitError, "already exists"):
            kit.build(self.repo, self.draft(), package)

    def test_build_is_byte_identical_and_changes_when_parameter_changes(self):
        draft = self.draft()
        first = self.archive(draft, "one.zip")
        second = self.archive(copy.deepcopy(draft), "two.zip")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        draft["overrides"]["pregrasp_distance_m"] = .06
        third = self.archive(draft, "three.zip")
        self.assertNotEqual(first.read_bytes(), third.read_bytes())

    def test_declared_stage_sequence_is_read_from_existing_contract(self):
        pick = kit.validate(self.repo, self.draft())
        place = kit.validate(self.repo, self.draft("place.scale.tray.v1"))
        self.assertEqual(pick["stages"][-1], "HOLD_CONFIRMED")
        self.assertNotIn("CENTER", pick["stages"])
        self.assertEqual(place["stages"][-2:], ["RELEASE_CONFIRMED", "RETREAT_CLEAR"])
        field = place["effective_parameters"]["stages.dmp_place.post_release_retreat.distance_m"]
        self.assertEqual(field["direction"], [-1, 0, 0])

    def test_untrusted_archive_manifest_cannot_self_certify(self):
        path = self.archive()
        def edit(members):
            effective = kit.parse_json(members["effective.json"])
            effective["execution_enabled"] = True
            members["effective.json"] = kit.json_bytes(effective)
            manifest = kit.parse_json(members["manifest.json"])
            manifest["execution_enabled"] = True
            manifest["files"]["effective.json"] = kit.sha256(members["effective.json"])
            manifest["content_digest"] = kit.sha256(kit.json_bytes(manifest["files"]))
            members["manifest.json"] = kit.json_bytes(manifest)
            members["SHA256SUMS"] = ("".join(kit.sha256(data) + "  " + name + "\n"
                                                for name, data in sorted(members.items()) if name != "SHA256SUMS")).encode()
        with self.assertRaisesRegex(kit.KitError, "Source-derived content"):
            kit.verify(self.repo, self.mutate_zip(path, edit))

    def test_unexpected_missing_and_traversal_archive_members_rejected(self):
        path = self.archive()
        edits = [lambda m: m.update({"credentials.txt": b"secret"}),
                 lambda m: m.pop("contract.json"),
                 lambda m: m.update({"../escape": b"escape"})]
        for edit in edits:
            with self.subTest(edit=edit), self.assertRaises(kit.KitError):
                kit.verify(self.repo, self.mutate_zip(path, edit))

    def test_duplicate_and_symlink_archive_entries_rejected(self):
        for kind in ("duplicate", "symlink"):
            path = self.root / (kind + ".zip")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("draft.json", b"{}")
                    if kind == "duplicate":
                        archive.writestr("draft.json", b"{}")
                    else:
                        info = zipfile.ZipInfo("link")
                        info.create_system = 3
                        info.external_attr = (stat.S_IFLNK | 0o777) << 16
                        archive.writestr(info, b"/etc/passwd")
            with self.subTest(kind=kind), self.assertRaises(kit.KitError):
                kit.verify(self.repo, path)

    def test_oversized_expanded_entry_rejected_without_extracting(self):
        path = self.root / "bomb.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("draft.json", b"x" * (kit.MAX_MEMBER_BYTES + 1))
        with self.assertRaisesRegex(kit.KitError, "size bound"):
            kit.verify(self.repo, path)

    def test_json_duplicate_keys_nonfinite_and_malformed_rejected(self):
        for text in ('{"a":1,"a":2}', '{"a":NaN}', '{"a":1e999}', '{', '[]x'):
            with self.subTest(text=text), self.assertRaises(kit.KitError):
                kit.parse_json(text)

    def test_version_id_and_template_unknown_fields_rejected(self):
        for key, value in (("version", "latest"), ("version", "01.2.3"),
                           ("function_id", "../unsafe"), ("function_id", "x")):
            draft = self.draft()
            draft[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(kit.KitError):
                kit.validate(self.repo, draft)
        draft = self.draft()
        draft["template"]["extra"] = "x"
        with self.assertRaises(kit.KitError):
            kit.validate(self.repo, draft)

    def test_cli_machine_json_success_and_failure(self):
        for command, expected in ((["catalog"], 0), (["run"], 2), (["validate", "/missing"], 2)):
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = cli.main(["--repo", str(self.repo)] + command)
            report = json.loads(stream.getvalue())
            self.assertEqual(code, expected)
            self.assertEqual(report["ok"], expected == 0)

    def test_cli_clone_build_verify(self):
        draft = self.root / "cli.json"
        archive = self.root / "cli.zip"
        commands = [["clone", "pick.scale.tray.v1", "--id", "customer.pick", "--version", "0.1.0", "--output", str(draft)],
                    ["validate", str(draft)], ["explain", str(draft)],
                    ["build", str(draft), "--output", str(archive)], ["verify", str(archive)]]
        for command in commands:
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = cli.main(["--repo", str(self.repo)] + command)
            self.assertEqual(code, 0, stream.getvalue())
            self.assertTrue(json.loads(stream.getvalue())["ok"])

    def test_cli_replay_fail_and_incomplete_have_nonzero_exit(self):
        import function_authoring
        for status in ("PASS", "FAIL", "INCOMPLETE"):
            fake = SimpleNamespace(run_suite=lambda repo: {"status": status})
            stream = io.StringIO()
            with mock.patch.object(function_authoring, "replay", fake, create=True), contextlib.redirect_stdout(stream):
                code = cli.main(["--repo", str(self.repo), "replay"])
            self.assertEqual(code, 0 if status == "PASS" else 1)
            self.assertEqual(json.loads(stream.getvalue())["ok"], status == "PASS")


if __name__ == "__main__":
    unittest.main()
