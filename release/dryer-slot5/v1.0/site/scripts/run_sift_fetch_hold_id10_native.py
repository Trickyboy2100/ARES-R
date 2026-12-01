"""Canonical hold child. Run only the audited source prefix; no reset path."""
from pathlib import Path

from ares_r.demos.sift_hold_delivery import SOURCE, hold_source

ROOT=Path(__file__).resolve().parents[1]

if __name__=='__main__':
    path=ROOT/SOURCE
    text=hold_source(path.read_bytes())
    exec(compile(text,str(path),'exec'),dict(__name__='__main__',__file__=str(path)))
