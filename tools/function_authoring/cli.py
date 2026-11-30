#!/usr/bin/env python3
"""Offline CLI; there is intentionally no run, execute, install or deploy command."""
import argparse
import json
from pathlib import Path
import sys

if __package__:
    from . import kit
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from function_authoring import kit


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise kit.KitError("CLI_ARGUMENTS", message)


def parser():
    result = Parser(description="ARES offline function authoring; never connects to a robot")
    result.add_argument("--repo", required=True, help="Explicit local ARES-R source snapshot (read-only)")
    commands = result.add_subparsers(dest="command", required=True, parser_class=Parser)
    commands.add_parser("catalog", help="List local templates and exposed fields")
    clone = commands.add_parser("clone", help="Create a source-bound OFFLINE_DRAFT JSON")
    clone.add_argument("block_id")
    clone.add_argument("--id", required=True, dest="function_id")
    clone.add_argument("--version", required=True)
    clone.add_argument("--output", required=True)
    for name in ("validate", "explain"):
        commands.add_parser(name).add_argument("draft")
    build = commands.add_parser("build", help="Create an immutable data-only candidate ZIP")
    build.add_argument("draft")
    build.add_argument("--output", required=True)
    commands.add_parser("verify", help="Cross-check ZIP content against local template sources").add_argument("archive")
    commands.add_parser("replay", help="Run existing offline contract/frozen-evidence suite")
    audit = commands.add_parser("audit", help="Read-only local handover inventory")
    audit.add_argument("--output")
    pose = commands.add_parser("pose-preview", help="Offline coordinate calculation; no motion")
    pose.add_argument("input_json")
    pose.add_argument("--output")
    return result


def main(argv=None):
    try:
        args = parser().parse_args(argv)
        repo = Path(args.repo).resolve()
        if not repo.is_dir():
            raise kit.KitError("REPO_NOT_FOUND", "Explicit local source directory does not exist")
        if args.command == "catalog":
            report = kit.catalog(repo)
        elif args.command == "clone":
            draft = kit.clone(repo, args.block_id, args.function_id, args.version)
            kit.write_exclusive(args.output, kit.json_bytes(draft))
            report = {"draft": draft, "output": args.output, "execution_enabled": False}
        elif args.command in ("validate", "explain"):
            report = getattr(kit, args.command)(repo, kit.read_json(args.draft))
        elif args.command == "build":
            report = kit.build(repo, kit.read_json(args.draft), args.output)
        elif args.command == "verify":
            report = kit.verify(repo, args.archive)
        elif args.command == "replay":
            if __package__:
                from . import replay
            else:
                from function_authoring import replay
            report = replay.run_suite(repo)
        elif args.command == "audit":
            if __package__:
                from . import audit
            else:
                from function_authoring import audit
            report = audit.audit(repo)
        else:
            if __package__:
                from . import pose_preview
            else:
                from function_authoring import pose_preview
            report = pose_preview.preview(kit.read_json(args.input_json))
        output = getattr(args, "output", None)
        if output and args.command in ("audit", "pose-preview"):
            kit.write_exclusive(output, kit.json_bytes(report))
        # Replay failures remain machine-visible as nonzero exit codes. The suite
        # owns the distinction between synthetic contracts and frozen evidence.
        ok = not (isinstance(report, dict) and
                  (report.get("success") is False or report.get("passed") is False
                   or report.get("ok") is False or report.get("status") in ("FAIL", "INCOMPLETE")))
        print(json.dumps({"ok": ok, "command": args.command, "result": report},
                         ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if ok else 1
    except kit.KitError as exc:
        print(json.dumps({"ok": False, "error": {"code": exc.code, "message": str(exc)}}, ensure_ascii=False))
        return 2
    except (OSError, ValueError, TypeError, KeyError, ImportError, OverflowError) as exc:
        print(json.dumps({"ok": False, "error": {"code": "OFFLINE_OPERATION_FAILED", "message": str(exc)}}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
