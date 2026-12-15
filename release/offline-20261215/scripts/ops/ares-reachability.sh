#!/usr/bin/env bash
# Standalone offline workstation. No ROS environment or service startup required.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"
for py in worklog/runtime/reachability/venv/bin/python .venv/bin/python python3; do
    if "$py" -c 'import numpy, scipy' >/dev/null 2>&1; then
        export PYTHONPATH="$root/src"
        export OPENBLAS_NUM_THREADS=1
        exec "$py" -B -m ares_r.reachability.server "$@"
    fi
done
echo '需要 Python 3、NumPy 和 SciPy。请使用已有 ARES-R Python 环境。' >&2
exit 1
