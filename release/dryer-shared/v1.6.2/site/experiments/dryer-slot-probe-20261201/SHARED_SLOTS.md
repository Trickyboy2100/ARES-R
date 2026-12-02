# 烘干机六泊位共用取放候选

动作实现唯一来源：`dryer_actions.py` 中的 `run_fetch`、`run_place`。
入口 `dryer_slot.py` 只传动作 F/P 和泊位 1–6。原 AB2F5.py、AB2P5.py、fetch5.py 保留兼容。

| 泊位 | 注册表键 | 取 | 放 |
|---|---|---|---|
| 1 左上 | upper_left | AB1F1 | AB1P1 |
| 2 中上 | upper_middle | AB2F2 | AB2P2 |
| 3 右上 | upper_right | AB3F3 | AB3P3 |
| 4 左下 | lower_left | AB1F4 | AB1P4 |
| 5 中下 | lower_middle | AB2F5 | AB2P5 |
| 6 右下 | lower_right | AB3F6 | AB3P6 |

偏置读取 `worklog/runtime/operations/state.json → dryer.slots.<注册表键>`，取放共用，不复制数值。
全局让位高度读取同目录 `slot_parameters.json → slot_clearance_height_mm`，当前70mm。
站位编号仅用于功能命名，不自动移动底盘。

取：新鲜ID3 → 张开40% → MoveL80到预抓取 → MoveL20前伸55mm → 闭爪及稳定回读 → 原生ServoJ抬升70mm并后撤100mm → MoveL80到right/low_center持物结束。
放：MoveL80到right/low_center → 新鲜ID3 → MoveL80到泊位上方70mm → MoveL20下降 → 张开40% → MoveL20后退55mm → MoveL80到right/low_center结束。

在现场项目根目录运行：

```bash
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/dryer_slot.py --action F --slot 5 --execute
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/dryer_slot.py --action P --slot 5 --execute
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/cycle5.py --fetch-slot 5 --place-slot 5 --cycles 3 --execute
```

去掉单次入口的 `--execute` 仍会扫描，但不运动。循环入口去掉该参数只显示顺序，不扫描。
不同取放泊位可用 `--cycles 1` 转移一件物品；重复原位循环要求取放同一泊位，防止再次取空位、放入已占位。
循环开始前取料泊位应有料、右臂空手；跨泊位时放料位应为空。

循环日志沿用 `worklog/evidence/dryer-slot5-cycles/<run>/`（目录名为兼容保留），保存每次调用参数、耗时、退出码和输出。取料证据在 `dryer-slotN-fetch`，放料证据在功能代号目录。

本次仅软件复用及无运动回归验证。5号位保留此前实机历史；其他泊位的新完整动作链尚待逐项实机验证，未标记Golden或ROS交付。
