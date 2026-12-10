# 抓取功能与参数

## 共同流程

在指定工位静止 → 读取当前关节、TCP、工具与夹爪 → Epic匹配和新场景 → 检测坐标变换及任务偏置 → 预抓取规划 → 预开夹爪 → 接近目标 → 闭爪 → 延时回读和抓取验证 → 指定脱离/抬升 → 持稳结束。

新独立 Fetch 的末状态定义为 HOLD_CONFIRMED。原位抓放测试分支在持稳后继续下降、释放、退出和回center。提取独立 Fetch 时明确终止点，保留原先已验证的接近、闭合和抬升执行段。

自由空间复用现有 SceneAwareMotion/cuRobo；接触段沿用对应成功版本的动作和范围。每个新工位独立绑定目标、工具、物体、接触方向及退出通道。

## A0 料盘天平抓取 · AA0F0 / RA0F0

以下V2.0来自11月19–20日本地交付记录；本轮仅更新手册，未核实或改变现场当前alias绑定。来源V1.4通过不等于正式V2.0与ROS均重新验收。

- 检测使用 space2 / config1 / camera1，`320,2,1,1,1,0`。
- **正式 V2.0**：当前静止位姿 → 新鲜 ID1 观测及场景 → cuRobo 预抓取 → 40% 开爪 → 接近 → 闭爪验证 → 连续抬升 230 mm → HOLD。使用新 TCP 3、零任务偏置；不先去右前高位，不重复 ID1 检测。接触入口保留原生起点限值，不通过则停止。
- V2.0设计的原生默认入口 `function-AA0F0`（可明确选用 `function-AA0F0-v2.0`）；旧正版保留为 `function-AA0F0-v1.0`。AA0F0-B 归档隐藏，不删除；开发模式可勾选「显示归档功能」。
- 原生证据为新 TCP 3 下的 AA0F0-B V1.4，run `e2ede7bef25a42faa2a24c81abb50cd6`，`HELD_CONFIRMED`。V2.0 参数和工具绑定逐字节复制，独立版本目录承载，未将同一笔证据重复登记为新 ROS 实机结果。
- **RA0F0 V2.0**：`/ares_r/aa0f0/fetch_hold`，使用原 `FetchHold.action` 消息结构。交付模式可查阅同一取料卡的 ROS 信息；构建、跨机通信及独立实机验收以 ROS 清单为准。历史 B Action 和已发源码包继续保留。
- 历史 `right_arm_epic_pick_lift_v1` 经 `scripts/run_first_pick_demo.py` 执行，抬升100mm后HOLD，归档为 AA0F0-03。
- 230mm原位抓放复用 `scripts/run_pick_reset_demo.py`，归档为 AA0F0-02。当前来源是 roundtrip 参数及 source_parameters 快照。
- 旧正版 V1.0 仍调用原 HOLD 入口；100mm/230mm与面向下层烘干箱的交接高度分别登记，目录名称本身不改变既有执行高度。
- 11月13日原位抓放最新运行停在 RESET_CENTER。历史Golden仍保全，独立抓取段可按原始结果逐段复用，整体最新成功须另记。

## C0 筛网天平抓取 · ID6 历史版本

- 检测使用 space2 / config6 / camera1，`320,2,6,1,1,0`。
- Console旧别名 `demo-3-branch-sift-graspreset`；wrapper `scripts/run_sift_pick_reset_demo.py` 最终使用 `right_arm_shaiwang_pick_reset_v1`。
- 完整测试分支为抓取→抬升230mm→原位下降230mm→松爪→退出→全局center。
- 11月6日执行116.15s，结果 `PICK_LIFT_REPLACE_RESET_COMPLETE`。独立HOLD入口复用到抬升验证为止的步骤。
- 当前V12参数中目标平移偏置为[0,0,0]，姿态补偿为0；旧聊天里的−10°和毫米补偿不能直接重加。控制器工具已由现场重新定义，读取绑定工具版本。
- 夹爪延迟回读时刻[1.2,2.0,3.0]s；中心到位容差3mm/3°；任务水平容差4.5°。这些是该版本读数，其他Demo独立配置。
- 持物沿用 `DEMO_EXPOSED160_WIDTH100_REAR20_RETAINED_V2`。现场曾授权特定小突出物接触豁免；它属于该场景版本，迁移新工位时必须显式处理其适用范围。

## C0 筛网天平抓取 · ID10 / 新 TCP 3

- **AC0F0-02** 为原位抓放测试，别名 `demo-3-branch-sift-graspreset-tcp3-v2`。抓取、连续抬升 230 mm、原位放回、释放、退出、回 center。每次启动的准备与预检绑定本次输入。
- **AC0F0 / RC0F0 V2.0** 为独立取料持稳，原生别名 `function-AC0F0-v2.0`，ROS Action `/ares_r/ac0f0/fetch_hold`。当前 ROS 源码说明引用完整原位循环中抬升与回读的证据。独立 HOLD 与 ROS 实机分别验收。

## D1 / D2 专机抓取

| 功能 | 原生 / ROS | 可复用部分 | 新增绑定 |
|---|---|---|---|
| D2 右列取筛网 | AD1F0 / RD1F0 | Epic ID11 左列基准 + 独立筛网取料偏置 | 同帧示教取料偏置，验证取料和脱离路径 |
| D1 左列取料盘 | AD2F0 / RD2F0 | Epic ID11 直接定位，左列斜退 | 在地图 383 的 D1 左位验收新版完整流程 |

上表保留历史候选编号。导航站与动作映射见 [编号与工位](01-naming.md)。R11 V2.0 取料使用 ID11。需要实测左列没有料盘时 ID11 能否稳定返回同一基准，才能验证右列取料偏置。当前 R12 交付范围见 [R12 清单](16-ros-r12-delivery.md)。执行步骤为新鲜取料检测→预抓取→进入→闭合验证→脱离专机→持稳，槽内脱离轴以现场工装定义为准。

## 烘干箱六项抓取

| 原生 / ROS | 泊位 | 工位 | 待绑定的接触与脱离 |
|---|---|---|---|
| AB1F1 / RB1F1 | 上左 | B1 | 该槽取料TCP、进入深度、脱槽路径 |
| AB2F2 / RB2F2 | 上中 | B2 | 该槽取料TCP、进入深度、脱槽路径 |
| AB3F3 / RB3F3 | 上右 | B3 | 该槽取料TCP、进入深度、脱槽路径 |
| AB1F4 / RB1F4 | 下左 | B1 | 下层上方隔板净空、脱槽路径 |
| AB2F5 / RB2F5 | 下中 | B2 | 下层上方隔板净空、脱槽路径 |
| AB3F6 / RB3F6 | 下右 | B3 | 下层上方隔板净空、脱槽路径 |

共同步骤为检测烘干箱参考→解析指定泊位抓取TCP→前方预抓取→槽内接近→闭合验证→沿工装允许方向退出→到持稳位。槽内直接上抬230mm不能作为通用默认动作。各槽保留独立 `grasp_offset / approach_axis / approach_distance / withdraw_axis / withdraw_distance / hold_profile`。

当前六槽已有注册定义及目标解析接口，抓取模板、六份抓取偏置、物理脱离参数和逐槽验收仍需完成。放置目标与抓取TCP使用独立语义变换。

## 抓取输出与转移

Fetch输出应包含 object类型、payload_session、工具与夹持变换版本、实际末态TCP/关节、hold_profile、验证结果和证据路径。转场时使用明确的持物姿态与底盘路线，下一次Place根据当前物体和新检测建立目标。

参数原始路径、SHA和成功记录见[证据索引](08-evidence.md)。

## 2026-11-18 AA0F0原生验收更新

现归档为 V1.0：已完成ID1识别、抓取与连续230mm抬升持稳，HELD_CONFIRMED，总计117.54s，run be74bc64f77e46d48035d3d405af2482。逐项过程见docs/function-validation/records/AA0F0.md与总台账register.json。
## 历史版本记录：AA0F0-B V1.2 准备段

V1.2当时的准备段设计：**MoveL到右前高位并确认到位 → 新鲜扫描 → 按V1.1执行偏置抓取、连续抬升230mm、HOLD**。后半段参数保持一致。V1.2的MoveL准备段待实机验收，开发模式可选；V1.1及已交付ROS接口保留。详细参数见 `demos/right_arm_tray_fetch_hold_biased_v1/versions/1.2/`。
