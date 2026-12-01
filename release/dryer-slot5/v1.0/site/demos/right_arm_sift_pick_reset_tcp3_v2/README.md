# AC0F0-02 · TCP3 / ID10 · V2.0 候选

独立候选，沿用筛网抓取、抬升 230 mm、原位下降、释放、退出和回 center 的执行器。历史 ID6 参数和冻结清单不更新。首次检测和观测绑定使用 ID10（space 2 / camera 1，`320,2,10,1,1,0`）。

最新执行策略：升降沿用 Golden 的 Native ServoJ；候选不接入 MoveL。首次新鲜 ID10 与场景必须绑定，候选不重复识别；抬升后保留夹爪回读，不额外扫描。旧 Golden 的执行策略不随候选改动。

候选只接受 2026-11-19 重新标定的 TCP 3：XYZ `[1.380, -3.053, 189.261]` mm，旋转向量字段 `[0.014451326, -0.053075461, 1.472412099]` rad（按现有 SDK 字段约定）。校验实际规划请求和每个已打包 Native 段头，不复制旧轨迹，不改控制器工具。

开发入口拟绑定 `demo-3-branch-sift-graspreset-tcp3-v2`。启用之前必须留存相同输入哈希下的 ID10 新鲜观测、cuRobo 解、接触/抬升与返程验证、Native 打包及只读预检。启用后由控制台重新准备和执行，不消费验收用旧轨迹。

2026-11-19 5700 恢复后 ID10 单独匹配成功（2.38 s）；完整观测一次返回 3020，重试提交了 `OBS_P3_LIVE_1795088579787259813`。本地候选修正“禁用且 0°”的旧偏置检查，保留全部参数精确匹配。现场无运动回放通过预抓取规划（21.57 s）和抓取包构建，但抬升接触检查报 `CONTACT_TOOL_NON_TARGET_WORLD_COLLISION: observed_support_03_component_00_protruding_obstacle_015`。未打包、未放行开发入口、未发送运动。

## 局部模型修正

保存的第二帧槽口分解仅保留 8 个点，原始点云在相同测量范围内有 989 个有效样本。对未膨胀的夹爪组件，离该范围原始点的最小距离约 7.00 mm，出现在约 30.5 mm 升程、40% 开度。该数值不扣除传感器及连杆扫掠膨胀，不能作实际净空保证。

只在 ID10 对应固定槽口、仅起升初段的夹爪检查中用原始测量点替代粗盒。匹配条件包括位置、尺寸、点数、语义及观测绑定；保留至少 7 mm 的传感器膨胀、开度离散补偿、机械臂连杆与环境硬碰撞。由校验结果给出最大合格开度；抬升前和下降前均用实际夹爪回读绑定开度。原始数据不在本机，未把这一修正计为现场回放通过。

## 返场启用（无运动）

先将本候选相关代码与现场当前版本合并；不要用 Mac 的完整同名文件覆盖现场文件。特别保留现场 packager 和 sender 已有的 TCP 3 / 实际反馈改动。先确认控制台空闲、右臂已在当前 center、筛网在 C0 原槽，ID10 服务正常。以下三条均不发运动：

```sh
PYTHONPATH=src .venv/bin/python scripts/run_sift_pick_reset_tcp3_candidate.py --freeze-inputs
PYTHONPATH=src .venv/bin/python scripts/run_sift_pick_reset_tcp3_candidate.py --prepare
PYTHONPATH=src .venv/bin/python scripts/run_sift_pick_reset_tcp3_candidate.py --record-dryrun <PREPARED_DIR>
```

第三步校验该次绑定和六段 Native 文件，成功才在同一输入指纹下启用开发模式启动按钮。运行时重新取新鲜 ID10、场景和机器人状态，不会执行验收用旧轨迹。在功能墙选「开发模式 → 原生 → AC0F0-02」，按现场确认手动启动；停用使用控制台「停止并清除任务」，不替代物理急停。它不是 ROS 交付项，也不会在交付模式显示。
