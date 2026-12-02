"""Sequential AB2F5 / AB2P5 runner. Starts empty with the tray in slot 5."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=3)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--fetch-slot", type=int, choices=range(1, 7), default=5)
    parser.add_argument("--place-slot", type=int, choices=range(1, 7), default=5)
    args = parser.parse_args()
    if args.cycles < 1:
        parser.error("--cycles must be positive")
    if args.cycles > 1 and args.fetch_slot != args.place_slot:
        parser.error("Repeated cycles require the same fetch/place slot; use --cycles 1 for transfer")
    from slot_parameters import function_code
    blocks = [(function_code("F", args.fetch_slot), "F", args.fetch_slot),
              (function_code("P", args.place_slot), "P", args.place_slot)]
    if not args.execute:
        print(f"Prepared command sequence: {blocks[0][0]} -> {blocks[1][0]}, {args.cycles} cycles. Add --execute to run.")
        return
    output = ROOT / "worklog/evidence/dryer-slot5-cycles" / (str(time.time_ns()) + "-" + uuid.uuid4().hex[:8])
    output.mkdir(parents=True)
    state = dict(cycles_requested=args.cycles, cycles_completed=0, state="RUNNING",
                 started_at_unix=time.time(), stages=[], output=str(output))
    started = time.monotonic()
    child = None

    def save():
        state["elapsed_s"] = time.monotonic() - started
        temp = output / "result.tmp"
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
        temp.replace(output / "result.json")

    def stop(signum, frame):
        raise KeyboardInterrupt(f"Signal {signum}")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    save()
    print(f"Cycle logs: {output}", flush=True)
    try:
        for cycle in range(1, args.cycles + 1):
            for block, action, slot in blocks:
                log = output / f"cycle-{cycle:02d}-{block}.log"
                command = [sys.executable, "-u", str(HERE / "dryer_slot.py"), "--action", action, "--slot", str(slot), "--execute"]
                stage = dict(cycle=cycle, block=block, state="RUNNING",
                             started_at_unix=time.time(), command=command, slot=slot, action=action, log=str(log))
                state["stages"].append(stage)
                save()
                tick = time.monotonic()
                print(f"[{cycle}/{args.cycles}] {block} START", flush=True)
                env = dict(os.environ, PYTHONPATH=str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""))
                with log.open("x") as stream:
                    child = subprocess.Popen(command, cwd=ROOT, env=env,
                                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                             text=True, bufsize=1, start_new_session=True)
                    for line in child.stdout:
                        stream.write(line)
                        stream.flush()
                        print(line, end="", flush=True)
                    code = child.wait()
                    child = None
                stage.update(returncode=code, elapsed_s=time.monotonic()-tick,
                             finished_at_unix=time.time(), state="PASS" if code == 0 else "FAILED")
                save()
                if code:
                    raise RuntimeError(f"{block} failed in cycle {cycle}, exit={code}. Log: {log}")
            state["cycles_completed"] = cycle
            save()
        state["state"] = "COMPLETED"
    except BaseException as error:
        state.update(state="STOPPED" if isinstance(error, KeyboardInterrupt) else "FAILED",
                     error=str(error))
        if state["stages"] and state["stages"][-1]["state"] == "RUNNING":
            state["stages"][-1].update(state=state["state"], elapsed_s=time.monotonic()-tick)
        raise
    finally:
        if child is not None and child.poll() is None:
            # Let the existing child handler abort its owned motion and confirm termination.
            os.killpg(child.pid, signal.SIGINT)
            try:
                child.wait(timeout=20)
                state["child_exit_after_stop"] = child.returncode
            except subprocess.TimeoutExpired:
                state["state"] = "STOP_UNCONFIRMED"
                state["child_pid"] = child.pid
                print("Child stop remains unconfirmed; no further stages will start.", flush=True)
        save()
        print(json.dumps(state, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
