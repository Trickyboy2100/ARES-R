# D1 左列料盘取放 · Golden 1.0

2026-12-16，现场确认精度通过。此基线保留 R14-TCP15 的原编号、Action、PRE 和速度。版本名仅标识快照，未改动线上 commissioning 字段。

| 模块 | Epic | 最近一对完整任务 | 终态 |
|---|---|---:|---|
| RD1F0 | ID11 | 58.08 s | HOLD_LOWER_CENTER |
| RD1P0 | ID2 | 57.86 s | COMPLETED，RELEASED_CONFIRMED |

取放从 right/lower_center 独立启动。取料经过预点、前伸、闭爪、抬升、斜退、持物回位。放料经斜向让位、目标上方、下降、松爪、退出、空手回位。两者 --pre 均独立结束。正式命令从起点重新检测。验收时应核对场地、物料、夹爪、TCP15、现场监护和急停。

## 来源与复核

overlay 保持相对生产根目录的路径。manifest.json 记录 58 个文件，48 项随附。其余是现场配置、校准模型或二进制，按哈希从授权私有快照核对。配套工控机私有快照位于 ARES-R 下 worklog/runtime/deployments/D1-golden-20261216-01，SHA256SUMS 包含 98 个文件，含回放证据。不要将原始证据作为新任务输入。SDK、完整工控机基础系统和相机工程须另备。代码为 R14 上的增量。

仅在匹配的 R14-TCP15 副本中复现。ros/current 对应 release/ros1/R14-TCP15。使用 python3 verify.py 可核对本包，附加生产根路径可核对含外部依赖的版本。配套工控机已留有 D1-fetch-trial-20261216-01 和 D1-place-trial-20261216-01 的隔离测试、回滚脚本。服务为 ares-r-backend.service 与 ares-r-slot-blocks.service。回退提速时只撤回提速增量，勿覆盖当前持物、任务或标定状态。

## 速度基准

全局策略入口为 ros1/config/block_speeds_v2.json 与 src/ares_r/motion/block_speed.py。预抓取、前伸各 40 mm/s。抬升及斜退走 D 固定的原生程序，10 ticks、转向 0.2 rad/s，带料回位 100 mm/s。放置依次为 40、40、30、40、100 mm/s。PRE 保持 40 mm/s。分段限额和整机请求范围不同。业务机使用 run_block.py 和 /ares_r/dryer/run_block，业务反馈走 /ares_r/action/feedback。
