"""Read-only local inventory. No imports of application, ROS or device modules."""
import hashlib
from collections import Counter
from pathlib import Path

try:
    from .kit import read_json
except ImportError:
    from kit import read_json

MAX_INPUT_BYTES = 4 * 1024 * 1024


def _path(root, relative):
    if not isinstance(relative, str) or not relative:
        raise ValueError("RELATIVE_PATH_REQUIRED")
    p = Path(relative)
    if p.is_absolute() or ".." in p.parts or "\\" in relative:
        raise ValueError("UNSAFE_SOURCE_PATH")
    candidate = root / p
    # Do not follow links even within the checkout: the audit must be portable.
    cursor = root
    for part in p.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("SYMLINK_SOURCE_REJECTED")
    return candidate


def _inspect(root, relative, expected=None):
    row = {"path": relative, "expected_sha256": expected}
    try:
        path = _path(root, relative)
        if not path.is_file():
            row["state"] = "MISSING_LOCAL"
            return row
        row["size_bytes"] = path.stat().st_size
        if row["size_bytes"] > MAX_INPUT_BYTES:
            row["state"] = "PRESENT_NOT_HASHED_SIZE_LIMIT"
            return row
        row["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        row["state"] = ("HASH_MATCH" if row["sha256"] == expected else "HASH_MISMATCH") if expected else "PRESENT_UNPINNED"
    except (OSError, ValueError) as exc:
        row.update(state="UNREADABLE_OR_UNSAFE", error=type(exc).__name__ + ": " + str(exc))
    return row


def _json(root, relative):
    p = _path(root, relative)
    if not p.is_file() or p.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError("MISSING_OR_OVERSIZED_JSON:" + relative)
    return read_json(p, MAX_INPUT_BYTES)


def audit(repo):
    """Report declarations and local evidence separately; never upgrade readiness."""
    root = Path(repo).resolve(strict=True)
    registry_path = "release/ros1-business-blocks/block_registry.json"
    catalog_path = "docs/demo-handbook/catalog.json"
    reg = _json(root, registry_path)
    cat = _json(root, catalog_path)
    if not isinstance(reg, dict) or not isinstance(cat, dict):
        raise ValueError("AUDIT_OBJECT_REQUIRED")
    registry, catalog = reg.get("blocks"), cat.get("entries")
    if any(not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows)
           for rows in (registry, catalog)):
        raise ValueError("AUDIT_ROWS_MUST_BE_OBJECTS")
    rows = []
    for block in registry:
        source = block.get("profile_source")
        rows.append({
            "id": block.get("id"), "block_id": block.get("block_id"),
            "kind": block.get("kind"), "declared_acceptance": block.get("acceptance"),
            "declared_packaging_state": block.get("packaging_state"),
            "declared_physical_start_enabled": block.get("physical_start_enabled"),
            "source": _inspect(root, source, block.get("profile_sha256")) if source else {"state": "NOT_BOUND"},
        })
    capabilities = []
    registered_snapshots = {}
    for row in rows:
        source = row["source"]
        if source["state"] == "HASH_MATCH":
            registered_snapshots.setdefault(source["sha256"], []).append(source["path"])
    for entry in catalog:
        source = entry.get("parameter_path")
        evidence_paths = entry.get("evidence_paths", [])
        if not isinstance(evidence_paths, list) or not all(isinstance(p, str) for p in evidence_paths):
            raise ValueError("AUDIT_EVIDENCE_PATHS_MUST_BE_STRING_ARRAY")
        evidence = [_inspect(root, p) for p in evidence_paths]
        capabilities.append({
            "native_code": entry.get("native_code"), "ros_code": entry.get("ros_code"),
            "title": entry.get("title"), "legacy_block": entry.get("legacy_block"),
            "native_status_as_documented": entry.get("native_status"),
            "ros_status_as_documented": entry.get("ros_status"),
            "parameter": _inspect(root, source, entry.get("current_parameter_sha256")) if source else {"state": "NOT_DECLARED"},
            "matching_registered_snapshot_sources": sorted(set(registered_snapshots.get(entry.get("current_parameter_sha256"), []))),
            "snapshot_match_is_not_deployment_binding": True,
            "evidence_files": evidence,
            "evidence_scope": "LOCAL_FILE_PRESENCE_ONLY_NOT_PHYSICAL_ACCEPTANCE",
        })
    # Fixed categories: a checksum over code is not a claim of execution success.
    anchors = [
        "scripts/run_first_pick_demo.py", "src/ares_r/task_runtime.py", "src/ares_r/task_studio.py",
        "release/ros1-business-blocks/blocks/contracts.py",
        "release/ros1-business-blocks/blocks/runner.py",
        "release/ros1-business-blocks/blocks/replay_jobs.py",
        "release/ros1-business-blocks/blocks/canonical.py",
        "release/ros1-business-blocks/blocks/action_transport.py",
        "release/ros1-business-blocks/blocks/dryer_slots.py",
    ]
    abi = []
    for parent in (root / "ros1", root / "release/ros1-business-blocks"):
        if parent.is_dir() and not parent.is_symlink():
            for path in sorted(parent.rglob("*.action")):
                abi.append(_inspect(root, path.relative_to(root).as_posix()))
    all_files = [r["source"] for r in rows] + [r["parameter"] for r in capabilities]
    all_evidence = [f for r in capabilities for f in r["evidence_files"]]
    counts = dict(sorted(Counter(f["state"] for f in all_files).items()))
    evidence_counts = dict(sorted(Counter(f["state"] for f in all_evidence).items()))
    return {
        "schema_version": 1, "scope": "LOCAL_CHECKOUT_READ_ONLY",
        "physical_execution": False, "site_contacted": False,
        "readiness_inferred": False,
        "sources": [_inspect(root, registry_path), _inspect(root, catalog_path)],
        "summary": {"registry_blocks": len(rows), "handbook_entries": len(capabilities),
                    "registry_bound_profiles": sum(r["source"]["state"] != "NOT_BOUND" for r in rows),
                    "registry_start_enabled": sum(r["declared_physical_start_enabled"] is True for r in rows),
                    "parameter_states": counts, "evidence_states": evidence_counts},
        "blocks": rows, "handbook": capabilities,
        "source_anchors": [_inspect(root, p) for p in anchors], "ros_action_files": abi,
        "limitations": [
            "Registry and handbook have different purposes and dates; no automatic status reconciliation.",
            "Missing local evidence does not prove a historical run failed or that the site lacks the file.",
            "A file hash, documentation claim or offline replay never commissions a physical function.",
            "No archives are extracted, SDKs imported, services queried or source files modified.",
        ],
    }
