"""Shared entry: F=fetch, P=place; no motion without --execute."""
import argparse

def main(default_action=None, default_slot=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=("F", "P"), default=default_action, required=default_action is None)
    parser.add_argument("--slot", type=int, choices=range(1, 7), default=default_slot, required=default_slot is None)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--check-runtime", action="store_true")
    args = parser.parse_args()
    from dryer_actions import run_fetch, run_place, check_native, native_environment
    if args.check_runtime:
        check_native(native_environment())
        return
    (run_fetch if args.action == "F" else run_place)(args)

if __name__ == "__main__":
    main()
