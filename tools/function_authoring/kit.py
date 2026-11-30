"""Deterministic, data-only function authoring against a local ARES-R snapshot.

No source module is imported: stage constants are read with ast.literal_eval.
This deliberately does not load SDKs, ROS, task runners, HTTP clients or a planner.
The small validator is bespoke; schema.json documents its accepted envelope.
"""
import ast
import copy
import hashlib
import json
import math
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath


REGISTRY = "release/ros1-business-blocks/block_registry.json"
CONTRACTS = "release/ros1-business-blocks/blocks/contracts.py"
POLICY_REVISION = "OFFLINE_AUTHORING_ALLOWLIST_V1"
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_MEMBER_BYTES = 512 * 1024
MAX_ARCHIVE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
ARCHIVE_MEMBERS = frozenset(("draft.json", "effective.json", "contract.json",
                             "manifest.json", "SHA256SUMS"))
IDENTIFIER = re.compile(r"[a-z][a-z0-9._-]{2,79}\Z")
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-[A-Za-z0-9][A-Za-z0-9.-]{0,40})?\Z")
TEMPLATE_KEYS = frozenset(("block_id", "profile_revision", "profile_source",
                            "profile_sha256", "registry_sha256", "contracts_sha256"))
DRAFT_KEYS = frozenset(("schema_version", "function_id", "version", "lifecycle",
                        "execution_enabled", "template", "overrides"))

# These are authoring shape/range constraints, not a physical commissioning policy.
# Coupled values (lift total/partial heights, tool IDs, collision/speed settings,
# Epic command strings) are intentionally not exposed by this initial kit.
PICK_FIELDS = {
    "task_tcp_offset_m_rad": {"type": "pose6", "unit": "m,m,m,rad,rad,rad", "frame_key": "task_tcp_offset_frame"},
    "task_tcp_offset_m_rad_override": {"type": "pose6", "unit": "m,m,m,rad,rad,rad", "frame_key": "task_tcp_offset_frame"},
    "pregrasp_distance_m": {"type": "number", "unit": "m", "minimum": 0, "maximum": 1},
    "gripper_pregrasp_raw": {"type": "integer", "unit": "controller_raw", "minimum": 0, "maximum": 1000},
}
PLACE_FIELDS = {
    "stages.dmp_place.preplace_offset_body_m": {"type": "vector3", "unit": "m", "frame": "BODY"},
    "stages.dmp_place.descent_m": {"type": "number", "unit": "m", "minimum": 0, "maximum": 1, "frame": "BODY", "direction": "-Z"},
    "stages.dmp_place.post_release_retreat.distance_m": {"type": "number", "unit": "m", "minimum": 0, "maximum": 1, "direction_key": "stages.dmp_place.post_release_retreat.axis_body", "frame": "BODY"},
}


class KitError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def fail(code, message):
    raise KitError(code, message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    """Canonical bytes used by packages, digests and tests (UTF-8, LF)."""
    try:
        return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                           separators=(",", ":")) + "\n").encode("utf-8")
    except (TypeError, ValueError, UnicodeError, OverflowError, RecursionError) as exc:
        fail("INVALID_JSON", str(exc))


def _object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail("DUPLICATE_JSON_KEY", "Duplicate JSON key: " + key)
        result[key] = value
    return result


def parse_json(data):
    def invalid_constant(value):
        fail("NONFINITE_VALUE", "JSON constant is not finite: " + value)
    try:
        value = json.loads(data, object_pairs_hook=_object_pairs, parse_constant=invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, KitError):
            raise
        fail("INVALID_JSON", str(exc))
    # JSON permits 1e999; disallow it as well as explicit Infinity/NaN.
    json_bytes(value)
    return value


def read_json(path, max_bytes=MAX_SOURCE_BYTES):
    return parse_json(read_bytes(path, max_bytes))


def read_bytes(path, max_bytes=MAX_SOURCE_BYTES):
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size > max_bytes:
            fail("INPUT_SIZE_OR_TYPE", "Expected a bounded regular file: " + str(path))
        with path.open("rb") as stream:
            data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            fail("INPUT_TOO_LARGE", "Input exceeds byte limit")
        return data
    except OSError as exc:
        fail("INPUT_UNREADABLE", str(exc))


def safe_relative(value):
    if (not isinstance(value, str) or not value or "\\" in value or ":" in value
            or "\x00" in value or value.startswith("/") or value.endswith("/")):
        fail("UNSAFE_PATH", "Expected a normalized relative POSIX file path")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        fail("UNSAFE_PATH", "Path traversal or non-normalized path")
    return PurePosixPath(value)


def safe_source(repo, relative):
    """Resolve a source file inside repo; reject symlinks in every component."""
    root = Path(repo).resolve()
    if not root.is_dir():
        fail("REPO_NOT_FOUND", "Local repository directory does not exist")
    parts = safe_relative(relative).parts
    path = root
    for part in parts:
        path = path / part
        if path.is_symlink():
            fail("SYMLINK_SOURCE", "Source paths may not traverse symlinks: " + relative)
    try:
        path.resolve().relative_to(root)
    except ValueError:
        fail("SOURCE_ESCAPE", "Source escaped repository root")
    if not path.is_file():
        fail("SOURCE_MISSING", "Missing source: " + relative)
    return path


def write_exclusive(path, data):
    """Explicit output only, never overwrite an existing artifact or symlink."""
    path = Path(path)
    try:
        with path.open("xb") as stream:
            stream.write(data)
    except FileExistsError:
        fail("OUTPUT_EXISTS", "Output already exists: " + str(path))
    except OSError as exc:
        fail("OUTPUT_UNWRITABLE", str(exc))


def _at(value, dotted):
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            raise KeyError(dotted)
        value = value[part]
    return value


def _snapshot(repo):
    registry_bytes = read_bytes(safe_source(repo, REGISTRY))
    contracts_bytes = read_bytes(safe_source(repo, CONTRACTS))
    registry = parse_json(registry_bytes)
    rows = registry.get("blocks") if isinstance(registry, dict) else None
    if not isinstance(rows, list):
        fail("REGISTRY_INVALID", "Registry must contain blocks array")
    ids = [row.get("block_id") for row in rows if isinstance(row, dict)]
    if (len(ids) != len(rows) or any(not isinstance(v, str) for v in ids)
            or len(set(ids)) != len(ids)):
        fail("REGISTRY_INVALID", "Block IDs must be unique strings")
    constants = {}
    try:
        tree = ast.parse(contracts_bytes, filename=CONTRACTS)
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in ("PICK", "PLACE"):
                        if target.id in constants:
                            fail("CONTRACTS_INVALID", "Repeated stage constant")
                        constants[target.id] = ast.literal_eval(node.value)
    except (ValueError, SyntaxError, TypeError, RecursionError) as exc:
        fail("CONTRACTS_INVALID", "Stage definitions are not literal sequences: " + str(exc))
    for key in ("PICK", "PLACE"):
        seq = constants.get(key)
        if (not isinstance(seq, (list, tuple)) or not seq or
                not all(isinstance(v, str) and re.fullmatch("[A-Z0-9_]+", v) for v in seq)
                or len(set(seq)) != len(seq)):
            fail("CONTRACTS_INVALID", "Expected unique literal stage names for " + key)
    return rows, constants, sha256(registry_bytes), sha256(contracts_bytes)


def _load_template(repo, block_id):
    rows, constants, registry_hash, contracts_hash = _snapshot(repo)
    row = next((value for value in rows if value["block_id"] == block_id), None)
    if row is None:
        fail("UNKNOWN_BLOCK", "Block ID is not in the local registry")
    if row.get("kind") not in ("pick", "place"):
        fail("UTILITY_NOT_CLONED", "Keep the existing Utility ROS interface unchanged")
    if not row.get("profile_source") or not row.get("profile_sha256"):
        fail("PROFILE_NOT_BOUND", "No source-bound template exists for this block")
    profile_bytes = read_bytes(safe_source(repo, row["profile_source"]))
    if sha256(profile_bytes) != row["profile_sha256"]:
        fail("PROFILE_SHA_MISMATCH", "Template source differs from the registry SHA256")
    profile = parse_json(profile_bytes)
    if not isinstance(profile, dict) or profile.get("revision") != row.get("profile_revision"):
        fail("PROFILE_REVISION_MISMATCH", "Template revision differs from registry")
    template = {"block_id": block_id, "profile_revision": row["profile_revision"],
                "profile_source": row["profile_source"], "profile_sha256": row["profile_sha256"],
                "registry_sha256": registry_hash, "contracts_sha256": contracts_hash}
    return row, profile, template, list(constants[row["kind"].upper()])


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _check_value(path, value, spec):
    kind = spec["type"]
    if kind in ("vector3", "pose6"):
        length = 3 if kind == "vector3" else 6
        if not isinstance(value, list) or len(value) != length or not all(_number(v) for v in value):
            fail("PARAMETER_TYPE", path + " requires " + str(length) + " finite numbers")
        limits = [2.0] * 3 + ([math.pi * 2] * 3 if length == 6 else [])
        if any(abs(v) > bound for v, bound in zip(value, limits)):
            fail("PARAMETER_RANGE", path + " exceeds offline authoring envelope (2m / 2pi rad)")
    else:
        if not _number(value) or (kind == "integer" and type(value) is not int):
            fail("PARAMETER_TYPE", path + " requires a finite " + kind)
        if value < spec["minimum"] or value > spec["maximum"]:
            fail("PARAMETER_RANGE", path + " is outside authoring range")


def _fields(row, profile):
    result = {}
    if "task_tcp_offset_m_rad" in profile and "task_tcp_offset_m_rad_override" in profile:
        fail("AMBIGUOUS_OFFSET_FIELDS", "Both base and override TCP offsets exist; this kit does not guess executor precedence")
    for path, raw_spec in (PICK_FIELDS if row["kind"] == "pick" else PLACE_FIELDS).items():
        try:
            value = _at(profile, path)
        except KeyError:
            continue
        spec = copy.deepcopy(raw_spec)
        if "frame_key" in spec:
            try:
                spec["frame"] = _at(profile, spec.pop("frame_key"))
            except KeyError:
                fail("FRAME_UNSPECIFIED", "Template offset frame must be explicit")
            if spec["frame"] not in ("BODY", "TCP", "DETECTION"):
                fail("FRAME_UNSUPPORTED", "Unsupported template offset frame")
        if "direction_key" in spec:
            try:
                direction = _at(profile, spec.pop("direction_key"))
            except KeyError:
                fail("DIRECTION_UNSPECIFIED", "Retreat direction must be explicit")
            if (not isinstance(direction, list) or len(direction) != 3
                    or not all(_number(v) for v in direction)
                    or abs(sum(v * v for v in direction) - 1) > 1e-6):
                fail("DIRECTION_INVALID", "Retreat direction must be a finite unit vector")
            spec["direction"] = direction
        _check_value(path, value, spec)
        result[path] = {"spec": spec, "template_value": value}
    return result


def catalog(repo):
    rows, _, reg_hash, contracts_hash = _snapshot(repo)
    items = []
    for row in rows:
        item = {key: row.get(key) for key in ("block_id", "kind", "profile_revision", "acceptance")}
        item.update(authoring_available=False, execution_enabled=False, fields={})
        try:
            loaded, profile, _, _ = _load_template(repo, row["block_id"])
            item["fields"] = _fields(loaded, profile)
            item["authoring_available"] = True
        except KitError as exc:
            item["unavailable_reason"] = exc.code
        items.append(item)
    return {"schema_version": 1, "mode": "OFFLINE", "source_registry_sha256": reg_hash,
            "source_contracts_sha256": contracts_hash, "blocks": items,
            "execution_enabled": False, "acceptance_note": "Historical source metadata; not current site acceptance"}


def clone(repo, block_id, function_id, version):
    _, _, template, _ = _load_template(repo, block_id)
    draft = {"schema_version": 1, "function_id": function_id, "version": version,
             "lifecycle": "OFFLINE_DRAFT", "execution_enabled": False,
             "template": template, "overrides": {}}
    validate(repo, draft)
    return draft


def validate(repo, draft):
    if not isinstance(draft, dict) or set(draft) != DRAFT_KEYS:
        fail("DRAFT_FIELDS", "Draft must contain exactly: " + ", ".join(sorted(DRAFT_KEYS)))
    if type(draft["schema_version"]) is not int or draft["schema_version"] != 1:
        fail("SCHEMA_VERSION", "Only authoring schema version 1 is supported")
    if not isinstance(draft["function_id"], str) or not IDENTIFIER.fullmatch(draft["function_id"]):
        fail("FUNCTION_ID", "Function ID must match [a-z][a-z0-9._-]{2,79}")
    if not isinstance(draft["version"], str) or not VERSION.fullmatch(draft["version"]):
        fail("FUNCTION_VERSION", "Use an explicit numeric semantic version")
    if draft["lifecycle"] != "OFFLINE_DRAFT" or draft["execution_enabled"] is not False:
        fail("EXECUTION_FORBIDDEN", "Authoring packages cannot authorize execution")
    template = draft["template"]
    if not isinstance(template, dict) or set(template) != TEMPLATE_KEYS:
        fail("TEMPLATE_BINDING", "Template requires the exact source binding fields")
    if any(not isinstance(v, str) or not v for v in template.values()):
        fail("TEMPLATE_BINDING", "Template binding values must be nonempty strings")
    safe_relative(template["profile_source"])
    row, profile, current, stages = _load_template(repo, template["block_id"])
    if template != current:
        fail("SOURCE_BINDING_CHANGED", "Source registry/contracts/profile changed; clone a new explicit draft")
    overrides = draft["overrides"]
    if not isinstance(overrides, dict):
        fail("OVERRIDES_TYPE", "overrides must be an object keyed by allowed dotted parameter path")
    fields = _fields(row, profile)
    unknown = sorted(set(overrides) - set(fields))
    if unknown:
        fail("UNKNOWN_OVERRIDE", "Fields are not exposed by this template: " + ", ".join(unknown))
    effective = {}
    for path, field in sorted(fields.items()):
        value = overrides[path] if path in overrides else field["template_value"]
        _check_value(path, value, field["spec"])
        effective[path] = {"value": copy.deepcopy(value), "source": "override" if path in overrides else "template",
                           "source_profile_sha256": template["profile_sha256"], **field["spec"]}
    return {"valid": True, "mode": "OFFLINE", "function_id": draft["function_id"],
            "version": draft["version"], "kind": row["kind"], "template": current,
            "policy_revision": POLICY_REVISION, "effective_parameters": effective,
            "stages": stages, "lifecycle": "OFFLINE_DRAFT", "execution_enabled": False,
            "physical_acceptance": "NOT_ESTABLISHED",
            "limits_note": "Authoring shape limits do not establish collision, reachability or commissioning"}


def explain(repo, draft):
    result = validate(repo, draft)
    result["scope"] = "Whitelisted parameter projection only; not a complete executable profile"
    result["unchanged"] = ["source templates", "Golden executors", "ROS messages", "production config"]
    result["required_before_execution"] = ["canonical adapter release integration", "fresh observation/state binding",
                                            "site planning and physical acceptance"]
    return result


def _artifact_files(repo, draft):
    validated = validate(repo, draft)
    contract = {"schema_version": 1, "source_block_id": draft["template"]["block_id"],
                "kind": validated["kind"], "stages": validated["stages"],
                "source_contracts_sha256": draft["template"]["contracts_sha256"],
                "execution_enabled": False, "physical_motion": False,
                "note": "Existing business stage contract; no executor or physical acceptance bundled"}
    files = {"draft.json": json_bytes(draft), "effective.json": json_bytes(validated),
             "contract.json": json_bytes(contract)}
    hashes = {name: sha256(data) for name, data in sorted(files.items())}
    manifest = {"schema_version": 1, "format": "ARES_OFFLINE_FUNCTION_DRAFT_V1",
                "function_id": draft["function_id"], "version": draft["version"],
                "lifecycle": "OFFLINE_DRAFT", "execution_enabled": False,
                "policy_revision": POLICY_REVISION, "files": hashes,
                "content_digest": sha256(json_bytes(hashes)),
                "verification_scope": "Integrity against explicit local source snapshot; not a signature or execution release"}
    files["manifest.json"] = json_bytes(manifest)
    files["SHA256SUMS"] = ("".join(sha256(files[name]) + "  " + name + "\n"
                                       for name in sorted(files))).encode("ascii")
    if any(len(value) > MAX_MEMBER_BYTES for value in files.values()) or sum(map(len, files.values())) > MAX_TOTAL_BYTES:
        fail("PACKAGE_TOO_LARGE", "Draft package exceeds bounded offline size")
    return files, manifest


def build(repo, draft, output):
    files, manifest = _artifact_files(repo, draft)
    import io
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, data)
    data = stream.getvalue()
    write_exclusive(output, data)
    return {"built": True, "output": str(output), "archive_sha256": sha256(data),
            "content_digest": manifest["content_digest"], "execution_enabled": False,
            "lifecycle": "OFFLINE_DRAFT", "file_count": len(files)}


def verify(repo, archive_path):
    """Verify every member, then independently reconstruct against local sources."""
    import io
    raw = read_bytes(archive_path, MAX_ARCHIVE_BYTES)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            names = [entry.filename for entry in infos]
            if len(names) != len(set(names)):
                fail("ARCHIVE_DUPLICATE", "Duplicate archive member")
            if len(names) > len(ARCHIVE_MEMBERS):
                fail("ARCHIVE_MEMBERS", "Unexpected archive member count")
            for entry in infos:
                safe_relative(entry.filename)
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode) or entry.is_dir() or (stat.S_IFMT(mode) not in (0, stat.S_IFREG)):
                    fail("ARCHIVE_MEMBER_TYPE", "Only regular data files are accepted")
                if entry.flag_bits & 1:
                    fail("ARCHIVE_ENCRYPTED", "Encrypted entries are not accepted")
                if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    fail("ARCHIVE_COMPRESSION", "Unsupported compression")
                if entry.file_size > MAX_MEMBER_BYTES:
                    fail("ARCHIVE_TOO_LARGE", "Archive member exceeds size bound")
            if set(names) != ARCHIVE_MEMBERS:
                fail("ARCHIVE_MEMBERS", "Unexpected or missing archive files")
            if sum(entry.file_size for entry in infos) > MAX_TOTAL_BYTES:
                fail("ARCHIVE_TOO_LARGE", "Expanded archive exceeds size bound")
            actual = {}
            for entry in infos:
                with archive.open(entry) as stream:
                    data = stream.read(MAX_MEMBER_BYTES + 1)
                if len(data) > MAX_MEMBER_BYTES or len(data) != entry.file_size:
                    fail("ARCHIVE_SIZE_MISMATCH", "Expanded entry length mismatch")
                actual[entry.filename] = data
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
        fail("ARCHIVE_INVALID", str(exc))
    draft = parse_json(actual["draft.json"])
    expected, manifest = _artifact_files(repo, draft)
    for name in sorted(ARCHIVE_MEMBERS):
        if actual[name] != expected[name]:
            fail("ARCHIVE_CONTENT_MISMATCH", "Source-derived content or hashes differ: " + name)
    return {"verified": True, "archive_sha256": sha256(raw), "content_digest": manifest["content_digest"],
            "function_id": draft["function_id"], "version": draft["version"],
            "execution_enabled": False, "physical_acceptance": "NOT_ESTABLISHED",
            "verification_scope": manifest["verification_scope"]}
