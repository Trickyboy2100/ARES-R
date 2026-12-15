"""Synchronize both EG2-4C2 force thresholds via the existing ARES device owner."""
import argparse
import fcntl
import http.client
import json
import sys
from pathlib import Path


CONFIG = Path(__file__).resolve().parent / "config" / "gripper.json"
ARMS = ("right", "left")
LABEL = {"right": "右", "left": "左"}


def target_from(config):
    if not isinstance(config, dict) or set(config) != {"force_raw"}:
        raise ValueError("配置仅支持 force_raw")
    target = config["force_raw"]
    if type(target) is not int or not 100 <= target <= 1000:
        raise ValueError("force_raw 必须是 100–1000 的整数")
    return target


def request(body):
    # Never follow redirects, use a remote ROS master, or retry a lost write.
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=5)
    try:
        conn.request("POST", "/api/operations/gripper", json.dumps(body),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = json.loads(response.read())
        if response.status != 200:
            msg = data.get("error", "") if isinstance(data, dict) else ""
            raise RuntimeError("HTTP {} {}".format(response.status, msg))
        return data
    finally:
        conn.close()


def exchange(call, arm, target=None):
    op = "read_force" if target is None else "set_force"
    body = {"arm": arm, "operation": op}
    if target is not None:
        body.update(force_raw=target, authorization="SET MANUAL GRIPPER FORCE")
    data = call(body)
    if not isinstance(data, dict) or data.get("arm") != arm or data.get("operation") != op:
        raise RuntimeError("夹爪回执身份不符")
    if data.get("state") != "SUCCEEDED" or data.get("motion_sent") is not False:
        raise RuntimeError(str(data.get("error") or data.get("state") or "未确认"))
    raw = data.get("force_setting_raw")
    if type(raw) is not int or not 0 <= raw <= 1000:
        raise RuntimeError("夹爪力度回读无效")
    if target is not None and (raw != target or data.get("target_reached") is not True
                               or data.get("force_write") != "ACKNOWLEDGED"
                               or data.get("target_force_raw") != target):
        raise RuntimeError("力度写入未确认，回读 {}".format(raw))
    return raw


def sync(target, apply, call=request):
    values = {}
    attempted = []
    phase = "预读"
    try:
        # Read both first so an absent gripper does not cause a partial change.
        for arm in ARMS:
            values[arm] = exchange(call, arm)
        if apply:
            for arm in ARMS:
                if values[arm] != target:
                    phase = "写入"
                    attempted.append(LABEL[arm])
                    exchange(call, arm, target)
            if attempted:
                phase = "复核"
                for arm in ARMS:
                    values[arm] = exchange(call, arm)
                    if values[arm] != target:
                        raise RuntimeError("复核值 {}，目标 {}".format(values[arm], target))
    except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
        writes = "已尝试写入{}，请只读核对两侧".format("、".join(attempted)) if attempted else "未写入"
        raise RuntimeError("{}夹爪{}失败，{}。{}".format(LABEL[arm], phase, writes, exc)) from exc
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="同步两侧力度，默认只读")
    args = parser.parse_args()
    try:
        with CONFIG.open(encoding="utf-8") as file:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            target = target_from(json.load(file))
            values = sync(target, args.apply)
    except (OSError, ValueError, RuntimeError) as exc:
        print("[ARES-R] 力度未确认。{}。请在任务空闲时核对。".format(exc), file=sys.stderr)
        return 1
    print("[ARES-R] 夹爪力控阈值  右 {right}/1000  左 {left}/1000  配置 {target}/1000  {mode}".format(
        target=target, mode="已确认" if args.apply else "只读", **values), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
