# R10 候选 · 天平料盘与筛网取放 V3.0

沿用 R7 的 ROS1 Action `/ares_r/dryer/run_block`、统一反馈
`/ares_r/action/feedback` 和状态服务 `/ares_r/dryer/get_status`。
包内共 18 个功能块，含原有 12 个烘干机取放、2 个复位、2 个天平料盘 V3.0、
2 个天平筛网 V3.0。原生与 ROS 使用对应的 A、R 编号。

| 原生编号 | ROS `block_id` / `action_name` | Goal `expected_profile_revision` | Epic 5700 |
| --- | --- | --- | --- |
| AA0F0 | RA0F0 | `A0F0_LOWER_CENTER_V3.0` | ID1 料盘取 |
| AA0P0 | RA0P0 | `A0P0_LOWER_CENTER_V3.0` | ID9 料盘放 |
| AC0F0 | RC0F0 | `C0F0_LOWER_CENTER_V3.0` | ID10 筛网取 |
| AC0P0 | RC0P0 | `C0P0_LOWER_CENTER_V3.0` | ID8 筛网放 |

四项均使用空间 2、相机组 1。ROS Goal 的 `payload_session_id` 留空，
`target_id_or_slot_id` 留空或填 `0`。物料调度由上位应用管理，机器人返回
本次执行的夹爪读数及位姿证据。业务机先等到取料 Action 成功，再发送放料。
`GRASP_CONFIRMED` 只表示夹持回读符合该阶段判据。底盘交接信号仍为 false。

## 动作

- 取料从已到位的 `right/lower_center` 开始。静止扫描、预抓取、前伸、闭爪、
  夹持验证、竖直离开夹具、后撤并连续返回 `right/lower_center`。
  复用烘干机的接近/闭爪序列和同一 `withdraw_flow` 原生退槽/回位执行器。
  天平使用直接后撤；烘干机左侧泊位的侧移和转向留在原模块。
  采用 55 mm 预抓取、100 mm 水平后撤候选值。垂直离槽分别以料盘 70 mm 和筛网
  230 mm 起测。料盘值来自烘干机退槽参考，筛网值来自 ID10 历史成功；
  两项都需按新退槽和回位路径验收。
- 放料从已到位的 `right/lower_center` 开始，确认夹稳。
  MoveL 以 100 mm/s 请求速度到已保存的 `right/center`，到位后使用新鲜 ID9 或 ID8
  识别。目标上方分别保留料盘 60 mm、筛网 100 mm 的 BODY Z 净空。
  按新目标准备并运动到正上方，保持 XY 与姿态下降到放置点。到位才松爪；
  确认松爪后 BODY X− 退出 40 mm，再回 `right/lower_center`。
  放料延续料盘的 BODY yaw 0 与筛网的保持扫描位 yaw 策略。
- `center` 以保存位六轴定义为准；与 `lower_center` 的实际三轴差值记录在运行证据。
  现场需要先确认 center 持物扫描的视野。若 ID9/ID8 被遮挡，记录失败并保持夹持，
  后续用独立配置验证扫描让位。只对 Epic 3015/3020 作最多三次总尝试。
  2026-12-09 读取保存位，center 比 lower_center 高 130.008 mm，XY 保存值
  相差约 0.008 mm。
- 现场验收前保留两组历史原生程序、R9 包和版本路由。新版通过
  `expected_profile_revision` 选择，不改旧配置和已有编号。

## ROS 反馈与结果

| 阶段 | 含义 |
| --- | --- |
| `CHECK_LOWER_CENTER` | 新鲜状态确认起点在 lower_center |
| `VERIFY_INCOMING_GRIP` / `LIFT_TO_CENTER` | 放料入口确认夹稳，再移动到 center |
| `SCAN_ID1` / `SCAN_ID9` / `SCAN_ID10` / `SCAN_ID8` | 按动作请求匹配模板 |
| `OPEN_PREGRASP_ADVANCE_CLOSE` / `VERIFY_GRASP` | 到抓取点闭爪及持物读回 |
| `LIFT_WITHDRAW_AND_LOWER_CENTER` | 离开夹具、后撤并立即接续回位 |
| `PREPLACE_ABOVE_TARGET` / `DESCEND_BODY_Z` | 到泊位正上方和竖直下降 |
| `RELEASE` / `RETREAT` / `RETURN_LOWER_CENTER` | 释放、退出、回位 |
| `LOWER_CENTER_CONFIRMED` | 最终到位与对应的物料读回/释放证据 |

普通阶段为 `START`、`PASS`、`FAILED`，已确认里程碑为 `CONFIRMED`。
取料成功终态为 `HOLD_LOWER_CENTER`，持物状态为 `HELD_CONFIRMED`。
放料成功终态为 `COMPLETED`，持物状态为 `RELEASED_CONFIRMED`。
释放后退出失败仍会返回失败，并保留该次释放反馈。以 `run_id` 关联任务。

## 调用

```bash
rosrun ares_r_manipulation_blocks dryer_run.py --list
rosrun ares_r_manipulation_blocks dryer_run.py RA0F0
rosrun ares_r_manipulation_blocks dryer_run.py RA0P0
rosrun ares_r_manipulation_blocks dryer_run.py RC0F0
rosrun ares_r_manipulation_blocks dryer_run.py RC0P0
```

以上动作指令需机器人端安装新适配器并完成对应动作验收后使用。
候选出厂要求 `config/scale_lower_center_v3.site.json`，逐项登记现场验收证据、
TCP3 数值、保存位版本、检测目标范围、任务偏置、离槽高度和放置角度。
附带模板默认禁用。验收需分别检查两个工位的识别视野、全路径、夹具净空、
持物连续稳定性，以及两条独立 ROS 请求循环时的阶段和总耗时。
