# demo-7 · 秤上：筛网放置（预放置检测点上方 100 mm → 下降 100 mm 到检测点）→ 回 center

`demo_id: right_arm_shaiwang_cheng_place_v1`，控制台别名 `demo-7-shaiwang-placeto-cheng`，策略 `dmp_place`。

本 Demo 是 **demo-5**（`right_arm_dmp_place_v1`，`DMP_PLACE_2026_11_09_V9`）的
**参数级拷贝**：链路、脚本、开工自检、误检体素策略、松爪后退与回 center 合同完全复用，
差异只有两处 —— **检测配置 ID8** 与 **预放置/下降几何**：

| 项 | demo-5 | 本 Demo |
|---|---|---|
| 5700 抓取配置 | ID2（`320,2,2,1,1,0`） | **ID8**（`320,2,8,1,1,0`） |
| 预放置点偏移（相对检测返回点，BODY） | `[-0.023, -0.410, 0.100]` m | **`[0.0, 0.0, 0.10]` m**（正上方 100 mm） |
| 下降量 | 60 mm | **100 mm** |
| 放置点 | 预放置点下方 60 mm（= 检测点 + 偏移 − 60 mm） | **= 预放置点下方 100 mm = 检测返回点本身** |
| 夹持物 | 筛网 | 筛网（不变） |
| 起点 | DMP 抓取站 | 秤/称重工位（记为 `PLACE_STATION`；只作记录，全程不发底盘指令） |

起点就在作业站：不含抓取段（pick）、**不含底盘转场**，全程不发任何底盘指令
（`/api/operations/base-move`）。

## 链路

| 阶段 | 内容 | 来源 |
|---|---|---|
| 1 `place` | 5700 抓取配置 **ID8** 检测 → 预放置点（检测点 + BODY `[0, 0, +100]` mm）→ cuRobo 规划（硬水平 + FAST→QUALITY→QUALITY 重试）→ 控制器 MoveL 下降 100 mm 到检测点 → 松爪并回读确认 | demo-5 `stage_place` 原样 |
| 2 `center` | 回全局 center，`FORCE_RESCAN` 新扫描 + 当次派发，到位后 `check_center`（3 mm / 3°） | demo-5 `stage_center` 原样 |

## 开工自检（每次运行最先做，不满足直接拒绝且不运动）

| 项 | 判据 | 证据文件 |
|---|---|---|
| 站点速度上限 | `config/jaka_mini2_motion.site.json` 的 `max_velocity_rad_s` 必须**正好 0.2 rad/s**（高于=比验收值更快，低于=静默降速，两者都拒绝） | `<run>/site-ceiling.json` |
| 控制器 TCP | `/api/operations/telemetry` 右臂 `tool_id` 必须**等于 3**（tcp3，2026-11-04 起） | `<run>/tool-binding.json` |
| 控制器状态 | `errcode` / `emergency_stop` / `protective_stop` / `drag_mode` / `on_soft_limit` 必须全清 | `<run>/telemetry-before.json` |

期望值在 `parameters.json`：`required_site_max_velocity_rad_s: 0.2`、`required_tool_id: 3`。

## 前提（操作员保证）

- 底盘已停在 **秤/称重工位**并静止——本 Demo 不发底盘指令，也不需要转场；
- 右臂**已持住筛网**（demo-3 / demo-4 或其它链路完成抓取与抬升），下降/松爪前保持夹持；
- 左臂保持当前姿态不动；
- 控制器 `errcode` / 保护停已清零，现场监督与急停可用；
- 5700 **抓取配置 ID8** 能检测到放置目标（脚本下发 `320,2,8,1,1,0`；`config/system.json`
  里不需要新增 profile，`right_pick` 只当模板，space/object/camera 都会被显式覆盖）。

夹爪起始回读会写进 `01-dmp-place/gripper-before-place.json`：`position_raw > 600`
时打印 `payload may not be held` 警告，但**不拦停**（空抓与轻夹的回读相近，不能当判据）。

## 关键约定

- **不动底盘**：`parameters.json` 里没有 `base_transit` 段，脚本也不引用
  `config/manipulation_stations.json`；手臂目标全部是 BODY 系（随当次 5700 检测自洽），
  因此不受 AMR SLAM 位姿漂移影响。
- **预放置点偏移**（`stages.dmp_place.preplace_offset_body_m`）：本 Demo 为
  `[0.0, 0.0, 0.10]`，含义是**相对 5700 ID8 检测返回点的 BODY 偏移**
  （x 前 / y 左 / z 上，单位米），不是相对当前 TCP：

  ```
  preplace_body = detection_body + [0, 0, 0.10]
  place_body    = preplace_body - [0, 0, descent_m] = detection_body
  ```

  每次运行都会把「检测点 / 偏移 / 预放置点 / 下降点 / 当前 TCP / TCP→预放置点位移」
  写进 `01-dmp-place/preplace-offset.json`（毫米），并在日志里打印一行
  `"state": "PREPLACE_TARGET"`。要改偏移，二选一：
  - 改 `parameters.json:stages.dmp_place.preplace_offset_body_m`（永久）；
  - 或用 `--preplace-offset X Y Z` 单次覆盖（米，BODY 相对检测点）。
- **下降量与放置点**（`stages.dmp_place.descent_m`，本 Demo **0.100 m**）：BODY −Z，
  下降 100 mm 后末端正好落在 5700 检测返回点上；执行后用 TCP 实测位移复核（±3 mm）。
  `place = preplace − descent`，所以下降量直接决定放置深度。
  100 mm 是无接触行程（先到预放置点、再由控制器往下走），若现场发现该高度处 cuRobo
  规划被观测体素挡、或下降中途碰结构，可先单次用 `--preplace-offset 0 0 0.06` 回退到 60 mm。
- **下降方式**（`descent_mode: CONTROLLER_LINEAR_MOVE`）：预放置到位后**不经过 cuRobo**，
  直接读控制器实时 TCP，把 BODY −Z 的 100 mm 换算到控制器基座系，用控制器原生
  `linear_move`（MoveL）走一条竖直直线。速度 `descent_speed_mm_s`（10 mm/s，100 mm 约 10 s）。
  保留的守卫：控制器 errcode/急停/保护停/drag/软限位/碰撞 全清、`tool_id=3`、
  站点速度上限预检（用 IK 估算关节速度）、运动中每 50 ms 轮询（一出现 errcode/碰撞
  立即 `motion_abort()`）、到位后复核位移与横向偏差（`descent_tolerance_m` /
  `descent_lateral_tolerance_mm`）。证据：`01-dmp-place/descend.direct-move.json`。
  **注意**：这条路径不看观测体素模型，MoveL 会真实压到检测点，控制器碰撞保护可能触发
  （锁存后需示教器清除）。改回规划式下降：`descent_mode: "CUROBO_PLAN"`。
- **松爪后先沿 BODY x− 后退 40 mm**（`post_release_retreat`，沿用 demo-5）：
  再从「已脱离接触」的位姿规划回 center。本 Demo 的预放置点比 demo-5 高 100 mm、
  x/y 不偏移，关节余量不同，首次实机/分段运行需现场复核；`controller_body_move()`
  会在 MoveL 前用 IK 预判目标关节，越软限位时沿同方向**自动缩短行程**
  （`DISTANCE_CLAMPED` + `clamped_mm`），完全不可行才拒绝。
- **软限位快速失败**：`stage_center` 开工前先做 `soft_limit_report()`；起点任一关节
  已在 `[lower+soft, upper-soft]` 之外时立即 `START_POSE_OUTSIDE_SOFT_LIMIT` 失败并
  打印关节/允许区间（证据 `02-return-center/start-soft-limit.json`）。
- **起点倾斜门**（`platform.level_tolerance_deg`，默认 **5.0°**）：水平门限量的是
  **整条路径（含起点）**。若手臂当前 TCP 本来就倾斜超过 5.0°，任何规划都会以同一原因
  被拒——脚本会**在开工前直接拒绝**（`START_POSE_NOT_LEVEL`，见 `01-dmp-place/start-tilt.json`）。
  处理：先调平（跑 demo-0 回 center，或示教器调平），确需带倾斜起步时用
  `--level-tolerance <度>` 显式放宽。
- **进度输出**：每进入一个阶段打印一行 JSON（`stage` / `phase` / `prepare_elapsed_s` /
  `planning_elapsed_s` / `total_elapsed_s`），阻塞等待时每 5 s 打一行心跳；
  控制台的「当前阶段」与「准备/规划累计」就来自这些行。
- **同因重复轮次早停**：同一场景快照下 cuRobo 对同一请求是确定性的，整轮被同一原因拒掉时
  不再跑下一轮（`rounds-skipped.json`）。
- **下降必须是“可用的竖直线”**（现为**关闭**的精门限）：指标 `lateral_max_mm` /
  `z_min_below_goal_mm` 写 `<label>.descent-axis.json`，超标只 WARNING
  （`platform.descent_axis_gate_enabled = false`）。
- **落点穿透豁免**（`goal_collision_waiver`，本 Demo **关闭**，与 demo-5 一致）：
  现场确认某些体素为误检时才开；开启后只有全部匹配 `allowed_prefixes` 且深度 ≤
  `max_penetration_mm` 才豁免，否则整次拒绝（fail-closed）。
- **起点穿透豁免**（`start_collision_waiver`，默认开启，与 demo-5 一致）：
  仅针对 `INVALID_START_COLLISION`，只豁免实际穿透且前缀在白名单、深度 ≤ 5 mm 的对象。
- **已在预放置点则不重跑**（`skip_preplace_within_tolerance_m`，默认 5 mm）。
- **偏航**：默认保持下发现场的 TCP yaw（`yaw_target_deg: null`，与 demo-5 一致）。
- **场景策略**：放置段 `AUTO_FRESH`，回 center 段 `FORCE_RESCAN`。
- **持物碰撞体**：默认不下发（`attach_payload_collision: false`）。
- **回 center 的目标 IK 初值**（`stages.return_center.ik_seeds_rad`，**2026-11-13 实机失败后加入**）：
  规划器求 center 目标关节时，默认只用「当前关节 + 两个小偏置」作为数值 IK 初值。
  本 Demo 在 **100 mm 深位落料 + BODY x− 40 mm 后退**后，手臂停在 j6≈+299°、j4≈+155°
  的分支，三次尝试（FAST / QUALITY / QUALITY）全部停在
  `position=0.012646m orientation=9.903°`（`RUNTIME_GOAL_IK_NO_ACCEPTED_CANDIDATE`）——
  但 center **本身是可达的**（换腕部翻转初值即 0 mm / 0°）。
  现在参数里给了 2 个已验证初值（与 demo-0 `right_arm_return_center_v1` 同一组，
  首行就是 tcp3 的 center 分支，FK 残差 0.075 mm / 0.012°）。
  - 初值**只决定数值 IK 从哪里开始**：目标点仍是 `center_goal()`，成不成功仍由 worker 的
    ≤3 mm / ≤3° 残差合同判定，不参与任何执行数值与验收判据；
  - 每次运行写 `02-return-center/center-ik-seeds.json`（下发了几行初值 + 来源），
    失败时先看这个文件；
  - 最多 3 行×6 关节，非法行（不是 6 个有限数 / 超过 3 行）开跑前就 `SystemExit`。
- **授权短语**：CLI 用 `RIGHT DMP PLACE`（`parameters.json:authorization_phrase`，
  与 demo-5/6 共用控制台同一条命令，不能改）；下发到 `/api/operations/execute` 的仍是
  `RIGHT SCENE_AWARE SUPERVISED`（canonical_backend 只认这一句）。

## 运行

```bash
# 干跑（只做自检 + 检测 + 规划，不动任何轴）
PYTHONPATH=src .venv/bin/python scripts/run_dmp_place_demo.py \
  --demo-id right_arm_shaiwang_cheng_place_v1 --stage all

# 实机（现场确认必填）—— 与控制台卡片同一条命令
PYTHONPATH=src .venv/bin/python scripts/run_dmp_place_demo.py \
  --demo-id right_arm_shaiwang_cheng_place_v1 --stage all --execute \
  --authorization 'RIGHT DMP PLACE' --onsite-observer-confirmed

# 单段 / 组合
#   all / place_center = 放置（预放置 + 下降 100 mm + 松爪）+ 回 center
#   place              = 只做放置；可加 --stop-after preplace|descend|release 分段确认
#   center             = 只回 center
PYTHONPATH=src .venv/bin/python scripts/run_dmp_place_demo.py \
  --demo-id right_arm_shaiwang_cheng_place_v1 --stage place --stop-after preplace --execute \
  --authorization 'RIGHT DMP PLACE' --onsite-observer-confirmed

# 2026-11-13 首次实机：放置段已跑完，只差回 center（物件已放下，不要再跑 place）
PYTHONPATH=src .venv/bin/python scripts/run_dmp_place_demo.py \
  --demo-id right_arm_shaiwang_cheng_place_v1 --stage center --execute \
  --authorization 'RIGHT DMP PLACE' --onsite-observer-confirmed

# 停止
PYTHONPATH=src .venv/bin/python scripts/run_dmp_place_demo.py --stop
```

不传 `--output` 时证据落在
`worklog/evidence/demo-runs/right_arm_shaiwang_cheng_place_v1/run_<timestamp_ns>/`；
控制台验收要求 `last-run.json` 的 `result == PLACE_CENTER_COMPLETE`
（单段时为 `AT_PREPLACE` / `AT_DESCENT` / `PLACED_AND_RELEASED` / `AT_CENTER`）。

## 安全约束（代码强制）

1. 必须 `--execute` **且** `--authorization 'RIGHT DMP PLACE'` **且**
   `--onsite-observer-confirmed`；
2. 每个输出目录每段只能派发一次（`<label>.dispatched-once.json` 在派发**前**写入）；
3. 控制器 `errcode` / `emergency_stop` / `protective_stop` / `drag_mode` /
   `on_soft_limit` 未清零时拒绝任何运动；
4. 站点速度上限不是 0.2 rad/s 时拒绝（高于/低于都拒绝）；控制器 `tool_id` 不是 3 时拒绝；
5. 每次规划尝试都要求 `base_pose_revision` 不变，否则目标作废；
6. 目标碰撞用**当次最新扫描**判定（`INVALID_START_COLLISION` / `INVALID_GOAL_COLLISION`
   会中止而不是绕过）；
7. 松爪前必须确认到位（预放置点 ±5 mm、下降位移 ±3 mm）；
8. 不清除任何控制器错误/保护停——人工确认后重跑；
9. 左臂（非作业臂）在放置段执行前后做关节/工具一致性检查；
10. 全程不发底盘指令（无 `base-move`），因此不受 AMR SLAM 漂移影响。

## 证据

```
01-dmp-place/     gripper-before-place.json, detection.json, preplace-offset.json,
                  place-contract.json, start-tilt.json, preplace_r*/descend_r* 的
                  attempt/level/axis-proof/plan_handle, plans.json,
                  planned-tool-binding.json, preplace-arrival.json | preplace-skipped.json,
                  descent-check.json, stop-after-*.json, release.json,
                  goal-collision.json | goal-collision-waiver-<label>.json,
                  <label>.telemetry-dispatch.json / .execute-request.json / .result.json,
                  retry-<label>-1/（仅命中已知零运动瞬态时）
02-return-center/ center-goal.json, center_r1.*, center-check.json
site-ceiling.json, tool-binding.json, telemetry-before.json,
dry-run.json | demo-run.json, summary.json, result.json, last-run.json
```

## 已知限制

- **2026-11-13 后续两次失败（都已处理）**：
  ① **`errcode=983064  Protective stop since it's nearby singularity position`**：
  预放置段规划路径从远端斜向进点（起点 TCP `[725.8,-318.5,1228.9]` → 目标 `[632.4,-217.0,1133.6]`，
  同时 x−93 / y+102 / z−95 mm），控制器在奇异附近自己保护停了。**保护停是控制器锁存的，
  必须示教器清除**；重试前建议先把手臂回到 center（先跑 `--stage center` 或 demo-0），
  再从身体前方进预放置点，避免远距离斜向穿行（demo-6 的 hongganxiang 跑也遇过 j3≈0
  肘奇异的同类问题）。
  ② **`tcp position failed: (-3,)`**：预放置已到位（误差 1.28 mm、夹爪 raw 67 持物），
  下降段刚开始读控制器 TCP 就返回会话错码，脚本直接抛异常——下降段**一次都没派发**（零运动）。
  SDK 只读会话损坏不会自愈，与运动轮询 `poll()` 同一个坑；现在 `controller_body_move`
  **起步前所有只读查询**（robot status / tool id / limit / collision / TCP / joints）都走
  `sdk_read()`：4 次重试、第 2 次失败后重建一次只读会话；仍失败则 `SystemExit`
  （fail-closed，不发出任何运动指令）。
- **2026-11-13 首次实机（`run_1794550255916757833`）**：放置段**完整成功**——ID8 检测
  `[709.6,-212.7,1033.9]` mm → 预放置 z+100 → 到位误差 **1.26 mm** → 控制器 MoveL 下降
  **100.02 mm** → 松爪回读确认 → 沿 BODY x− 后退 **39.99 mm**（误差 0.05 mm），
  `PLACED_AND_RELEASED`；随后回 center 段因上文的目标 IK 初值问题失败（已修，
  **尚未复跑**）。
- 「place + center」组合尚未做过实机端到端验收（含修后的回 center 复跑）。
- 5700 检测点会漂移（同工位不同批次 ±10 mm 量级），预放置点始终按当次检测计算；
  因为本 Demo 的放置点**就是检测点本身**，检测漂移会直接变成放置点漂移。
- 底盘必须由操作员事先停在秤/称重工位：本 Demo 不校验也不修正底盘位置。
- 腕部自观测残影（`observed_remaining_observed_unknown_occupied_*`）偶尔会让**目标位姿**
  被判碰撞（`INVALID_GOAL_COLLISION`，典型穿透 0.5–3 mm）：已在预放置点时会被
  `skip_preplace_within_tolerance_m` 跳过；否则先把手臂抬开 30–60 mm 再重规划。
- 控制器瞬态 `errcode=4128769`（派发瞬间 servo 激活前被拒，**0 采样、无运动**）：本 Demo
  内置与 demo-0/demo-5/demo-6 同款的**单次自动重试**，四条必须同时成立——FAULT 且原因含
  `errcode=4128769`、原生 0 采样、控制器现在全清、关节与派发前相差 ≤0.2°。命中时在
  `<run>/retry-<label>-1/` 重新扫描、重新规划、再派发一次；其它任何失败一律直接上抛。
