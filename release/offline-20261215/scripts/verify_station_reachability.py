"""Compare the read-only workbench against historical 02 trajectory records."""

import argparse
import json
from pathlib import Path

import numpy as np

from ares_r.reachability.analysis import DRYER, analyze


def replay(evidence):
    paths = json.loads((evidence / "paths.json").read_text(encoding="utf-8"))["runs"]
    records = []
    for s in DRYER["samples"]:
        detail = analyze({"reference": s["id"], "layout": "R48"})
        assert len(detail["blocks"]) == 12
        r = next(b for b in detail["blocks"] if b["id"] == s["block"])
        candidates = [
            x
            for x in paths
            if x["source"].split("/")[1] == s["id"] and x["block"] == s["block"]
        ]
        assert len(candidates) == 4
        recorded = candidates[0]["stages"]
        delta = []
        for i, stage in enumerate(recorded):
            error = np.max(abs(np.array(stage["xyz"]) - r["stages"][i]["xyz"]))
            assert error <= 0.0051, (s["id"], i, error)
            delta.append(error)
        records.append(
            {
                "reference": s["id"],
                "block": s["block"],
                "matched_stages": len(delta),
                "max_abs_mm": max(delta),
                "status": r["status"],
                "reason": r["reason"],
            }
        )
    assert len(records) == 32
    assert len({r["block"] for r in records}) == 11
    return {
        "observations": len(records),
        "independent_blocks": sorted({r["block"] for r in records}),
        "stages": sum(r["matched_stages"] for r in records),
        "max_abs_mm": max(r["max_abs_mm"] for r in records),
        "records": records,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", type=Path)
    print(
        json.dumps(replay(parser.parse_args().evidence), indent=2, ensure_ascii=False)
    )
