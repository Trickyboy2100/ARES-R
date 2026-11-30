# Offline function authoring

Python 3.8+ standard library. No device SDK, ROS server, network or GPU is needed.

[中文入口与完整教程](../../docs/handover/offline-kit/README.md)

From the repository root:

```bash
python3 tools/function_authoring/cli.py --repo . catalog
python3 tools/function_authoring/cli.py --repo . replay
python3 -m unittest discover -s tools/function_authoring/tests -q
```

The tool creates source-bound **OFFLINE_DRAFT** data packages. It has no run,
execute, install or deploy command. Replay labels distinguish synthetic contracts
from archived result verification; neither commissions a new physical function.

Sources are checked against the selected local checkout. Old draft bindings or
pinned replay source modules may fail after an upstream update; review and update
the binding explicitly instead of replacing the checksum to suppress the error.
