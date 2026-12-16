"""Read-only integrity check of Golden D1."""
import hashlib
import json
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
items = json.loads((here / "manifest.json").read_text())
root = Path(sys.argv[1]) if len(sys.argv)>1 else here / "overlay"
failed = []
checked = 0
for name,item in items.items():
    if not item["included"] and len(sys.argv)==1:
        continue
    path = root / name
    checked += 1
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=item["sha256"]:
        failed.append(name)
print(json.dumps(dict(checked=checked, mismatches=failed)))
sys.exit(bool(failed))
