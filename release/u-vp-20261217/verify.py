"""Offline checks for the R14 U/VP source snapshot. No device or network access."""
import ast
import hashlib
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TREE = HERE / "overlay"
RUNTIME = TREE / "ros/current/robot-runtime"


def require(test, message):
    if not test:
        raise ValueError(message)


def files(site=None):
    manifest = json.loads((HERE / "manifest.json").read_text())
    paths = {str(p.relative_to(TREE)) for p in TREE.rglob("*")
             if p.is_file() and "__pycache__" not in p.parts}
    require(paths == {k for k, row in manifest.items() if row["included"]}, "overlay contents")
    for name, row in manifest.items():
        if row["included"]:
            data = (TREE / name).read_bytes()
            require(hashlib.sha256(data).hexdigest() == row["sha256"], name)
            if name.endswith(".py"):
                compile(data, name, "exec")
            if name.endswith(".json"):
                json.loads(data)
        if site:
            require(hashlib.sha256((site/name).read_bytes()).hexdigest() == row["sha256"], name)
    print("Verified", len(paths), "files plus", len(manifest)-len(paths), "external references" if not site else "external hashes")


def routes():
    for name in ("contracts.py", "u14_contract.py", "v16_contract.py", "direct_routes.py", "dryer-blocks.json"):
        require((RUNTIME/"action"/name).read_bytes() == (RUNTIME/"backend"/name).read_bytes(), name)
    sys.path.insert(0, str(RUNTIME/"backend"))
    import contracts
    import u14_contract as u
    import v16_contract as v
    u.register(contracts.BLOCKS)
    catalog = json.loads((HERE / "catalog.json").read_text())
    require(len(catalog) == 5 and {f["ros_code"] for f in catalog} == set(u.COUNTS) | {v.CODE}, "catalog")
    for item in catalog:
        row = item["block"]
        code = row["block_id"]
        module = v if code == v.CODE else u
        require(item["ros_code"] == code and row["runner_build"] == module.BUILD, code)
        goal = dict(block_id=code, expected_profile_revision=row["expected_profile_revision"],
                    target_id_or_slot_id=row["target_id_or_slot_id"], request_id="offline",
                    onsite_observer_confirmed=True, prepared_environment_confirmed=True)
        resolved = v.resolve(goal)
        require(resolved["ros_code"] == code and resolved["epic_id"] == row["epic_id"]
                and resolved["terminal_state"] == row["success_terminal_state"], code)
        if module is u:
            require(u.load_profile(TREE, code)["expected_count"] == row["expected_count"], code)
        else:
            require(row["speeds_mm_s"] == v.SPEED and row["release_policy"] == v.RELEASE_MODE
                    and row["motion_sessions"] == len(v.GROUPS), code)
    print("Validated 5 routes against backend and Action contracts")


def check_paths():
    # Only exercise the file-based plan binding with synthetic task metadata.
    node = next(n for n in ast.parse((TREE/"scripts/run_manual_pose.py").read_text()).body
                if isinstance(n, ast.FunctionDef) and n.name == "v16_plan_owner")
    ns = dict(json=json)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "binding", "exec"), ns)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        run, plan = "a"*32, "b"*32
        folder = root/"worklog/evidence/demo-console"/run
        job = root/"worklog/runtime/demo-console/job.json"
        job.parent.mkdir(parents=True)
        (folder/"native-run").mkdir(parents=True)
        job.write_text(json.dumps(dict(state="RUNNING", run_id=run, output=str(folder),
                                       strategy="ros_slot_supervised", demo_id="RV0P0", request_id="mock")))
        (folder/"authorization.json").write_text(json.dumps(dict(block_id="RV0P0", request_id="mock")))
        (folder/"native-run/push-plan.json").write_text(json.dumps(dict(plan_id=plan, manifest_hash="mock",
              arm="right", control_mode="JAKA_MOVEL", execution_package_ready=True)))
        rel = Path("worklog/evidence/manual-pose")/plan/"execute"
        bind = ns["v16_plan_owner"]
        require(bind(root, root/rel, "mock") and not bind(root, root/rel, "other"), "plan binding")
        if not bind(root, rel, "mock"):
            print("KNOWN LIMIT: relative execution paths miss the RV0P0 override and use the shared SLAM limit")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    files(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
    routes()
    check_paths()
