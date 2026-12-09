# 天平料盘与筛网 · V3.0 候选

2026-12-09 · 四项均通过离线回放、Catkin 构建和隔离 ROS Action 模拟。V3.0 现场部署和实机验收待确认。功能墙的默认版本与交付资格以控制台当前回读为准。

## 四个功能块

| ART 原生 | ROS `block_id` / `action_name` | Epic 5700 | `expected_profile_revision` |
| --- | --- | --- | --- |
| `AA0F0` · 天平取料盘 | `RA0F0` | ID1 | `A0F0_LOWER_CENTER_V3.0` |
| `AA0P0` · 天平放料盘 | `RA0P0` | ID9 | `A0P0_LOWER_CENTER_V3.0` |
| `AC0F0` · 天平取筛网 | `RC0F0` | ID10 | `C0F0_LOWER_CENTER_V3.0` |
| `AC0P0` · 天平放筛网 | `RC0P0` | ID8 | `C0P0_LOWER_CENTER_V3.0` |

## 动作与完成条件

- 取料从 `right/lower_center` 静止开始。扫描、预抓取、前伸、闭爪和夹持确认后，先沿 BODY Z+ 脱离夹具，再后撤并连续回 `right/lower_center`。收臂到位且夹稳才报告 `HOLD_LOWER_CENTER`。
- 放料从 `right/lower_center` 持物开始。以 100 mm/s 请求速度 MoveL 到 `right/center`，稳定后扫描。到泊位正上方后保持 BODY XY 和姿态，竖直下降到位才松爪。确认释放、退出并回 `right/lower_center` 后才报告 `COMPLETED`。
- 松爪已确认但退出失败时，最终结果报告失败，运行反馈仍保留已释放的证据。现场保存位中，`center` 比 `lower_center` 高约 130 mm，两者 XY 基本重合。

## ROS 包与版本

| 包 | 内容 |
| --- | --- |
| R7 · 14 项 | 烘干机 12 项取放、2 项复位 |
| R9 · 16 项 | 增加天平料盘取、放 |
| R10 · 18 项 | 更新天平料盘取放至 V3.0，加入天平筛网取放 V3.0 |
| R11 · 22 项 | 纳入相同的四项天平 V3.0 定义，另增加四项 DMP V2.0 定义 |

R10 沿用 R7 的 `/ares_r/dryer/run_block` Action、`/ares_r/action/feedback` 统一反馈及 `/ares_r/dryer/get_status` 状态服务。反馈的 `action_name` 为实际 ROS 功能块号，`stage` 和 `state` 记录阶段及其结果。业务系统按 `run_id` 关联反馈，并以相应 Action 的最终 Result 推进下一步。客户端包条目、版本参数与现场验收分开登记。

## 现场先核对

1. 持料盘、持筛网分别稳定在 `right/center`，验证 ID9、ID8 能否识别空夹具。
2. 分别验证料盘和筛网垂直脱离夹具、后撤和连续回 `right/lower_center` 的完整路径及夹持稳定性。
3. 每个对象分别验证独立取、放的原生流程和 ROS Result，记录版本、工具、阶段耗时及末态。

候选参数和阶段契约见仓库 `release/ros1-slot-blocks/R10_SCALE_V3.md`。上位业务状态号见[业务状态与 ROS 动作登记](15-business-action-registry.md)。
