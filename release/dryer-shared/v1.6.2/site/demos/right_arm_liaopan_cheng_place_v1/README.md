# demo-1-liaopan-placeto-cheng · 料盘放置「程」专机

| 项 | 值 |
|---|---|
| 别名 | `demo-1-liaopan-placeto-cheng` |
| demo_id | `right_arm_liaopan_cheng_place_v1` |
| 策略 | `dmp_place`（与 demo-2 / demo-5 / demo-6 共用 `scripts/run_dmp_place_demo.py`） |
| 参数 revision | `LIAOPAN_CHENG_PLACE_2026_11_13_V1_ID9_Z60_D60` |
| 状态 | `CANDIDATE_UNVERIFIED`（无任何干跑/实机证据） |
| 夹持物 | 料盘 |
| 起点 | 放置站位静止、右臂已持料盘（本 Demo 不发底盘指令、不做抓取/转场） |

## 与源 Demo（demo-2 `right_arm_liaopan_hongganxiang_place`）的差异

| 项 | demo-2 | 本 Demo |
|---|---|---|
| 5700 抓取配置 | ID3（`320,2,3,1,1,0`） | **ID9（`320,2,9,1,1,0`）** |
| 预放置点 | 检测点 + 泊位偏置 `[70,-315,303]` mm | **检测点 + BODY z `+60 mm`**（x/y 不偏移） |
| 下降量 | 30 mm（控制器 MoveL） | **60 mm**（控制器 MoveL） |
| 放置点 | `lower_middle` 泊位参考点 | **检测返回点本身** |

其余全部沿用：末端 yaw 固定 0°、5° 水平硬门限、`hard_level_manifold`（EXPLICIT +
水平流形 IK 种子）、FAST/QUALITY 多轮、开工自检（0.2 rad/s + `tool_id=3`）、误检体素
碰撞后整族排除、松爪后 BODY x− 40 mm 后退、回 center 3 mm / 3°。

源 Demo 的 `parameters.json` / `demo.json` **不被本 Demo 修改**，差异只在本目录内。

## 几何

```
preplace_body = detection_body + preplace_offset_body_m   # = detection + [0, 0, +60] mm
place_body    = preplace_body - [0, 0, descent_m]         # = detection + [0, 0, 0]  = 检测点
```

- `preplace_offset_body_m = [0.0, 0.0, 0.060]`
- `descent_m = 0.06`
- 落点**完全由当次 ID9 检测返回点决定**，不读控制台六泊位注册表；检测点漂移会直接
  改变落点，实机前必须目视核对。
- 坐标系提醒：BODY 为右手系（x 前 / y 左 / z 上），偏置是相对检测返回点，不是相对
  当前 TCP。

## 运行

干跑（只做检测 + 规划，不动机器人）：

```bash
PYTHONPATH=src .venv/bin/python scripts/run_dmp_place_demo.py \
  --demo-id right_arm_liaopan_cheng_place_v1 --stage all
```

实机（现场监督 + 物理急停可用）：

```bash
PYTHONPATH=src .venv/bin/python scripts/run_dmp_place_demo.py \
  --demo-id right_arm_liaopan_cheng_place_v1 --stage all --execute \
  --authorization 'RIGHT DMP PLACE' --onsite-observer-confirmed
```

控制台：`/demo-console` → 选 `demo-1-liaopan-placeto-cheng` → 勾选现场确认 → 一键运行。

## 开工自检（每次运行最前面，不通过即拒绝且不运动）

1. `config/jaka_mini2_motion.site.json` 的 `max_velocity_rad_s` 必须正好 0.2
   → `site-ceiling.json`
2. 控制器右臂 TCP 必须 `tool_id=3` → `tool-binding.json`
3. 遥测必须有可信右臂状态；上一轮遗留 servo 会被幂等关闭 → `residual-servo-clear.json`

## 证据

`worklog/evidence/demo-runs/right_arm_liaopan_cheng_place_v1/run_<ts>/01-dmp-place/`

| 文件 | 内容 |
|---|---|
| `detection.json` | ID9 原始响应 + BODY 位姿 |
| `preplace-offset.json` | 检测点、偏移、预放置点、放置点、当前 TCP 位移 |
| `place-contract.json` | 本次生效的几何与门限（含 `hard_level_manifold`） |
| `preplace_r*.attempt*.json` / `preplace_r*.level.json` | 每轮规划结果与 5° 水平复核 |
| `preplace.failed.json` / `preplace.rounds-skipped.json` | 失败原因与同因早停 |
| `false-positive-voxels-preplace.json` / `goal-collision-waiver-*.json` | 碰撞豁免留痕 |

## 已知风险

- **ID9 是否已在 5700 相机侧登记必须现场核对**：命令失败会在 `detection.json` 的
  `raw_response` / `error` 里留证。
- 落点 = 检测点，没有泊位注册表做二次约束；检测漂移直接变成落点偏差。
- 下降段是控制器原生 MoveL（不经过 cuRobo），会真实压到目标位姿，控制器碰撞保护
  可能触发（锁存后需示教器清除）。
- 误检体素三族白名单是 demo-6 站点（DMP 专机台面）的批准，对本站点无批准效力，
  首次实机前必须按当次扫描重新确认；未确认时 fail-closed。
- 控制台 `dmp_place` 策略对子进程固定传 `RIGHT DMP PLACE`，因此本 Demo 的授权短语
  必须保持与该值一致。
