# ROS 统一动作反馈

## 订阅入口

业务系统只订阅 `/ares_r/action/feedback`。消息类型是 `ares_r_manipulation_blocks/BusinessFeedback`。`action_name` 使用功能块代码，如 `RB2F2`、`RB2P2` 或 `RAWU0-06`，可直接供程序筛选。当前汇总 [R12](16-ros-r12-delivery.md) 的烘干机六取六放、`RAWU0-06` 至 `RAWU0-09`，以及独立的 `RAWU0-02` CenterRestore。以下 DMP、U0 的历史阶段保留作开发参考。

```bash
rostopic info /ares_r/action/feedback
rostopic echo /ares_r/action/feedback
```

取放、复位仍由 `/ares_r/dryer/run_block` Action 接收 Goal。CenterRestore 使用 `/ares_r/center_restore`。两个 Action 各自的 `/feedback` 按 ROS1 Action 协议保留，原客户端可继续用 `feedback_cb`。订阅统一话题后，按 `run_id` 和 `action_name` 关联进度，最终以所调用 Action 的 Result 为准。`/ares_r/dryer/get_status` 可查询当前任务及最近保留的里程碑。

程序可直接订阅消息字段：

```python
import rospy
from ares_r_manipulation_blocks.msg import BusinessFeedback

def on_feedback(msg):
    if msg.action_name == "RB2F2" and msg.stage == "GRASP_CONFIRMED" and msg.state == "CONFIRMED":
        rospy.loginfo("已确认夹持，run_id=%s", msg.run_id)

subscriber = rospy.Subscriber("/ares_r/action/feedback", BusinessFeedback, on_feedback)
```

## 字段

| 字段 | 含义 |
|---|---|
| action_name | 功能块代码。程序按这个值区分动作。 |
| run_id | 后端本次运行 ID，同一功能再次执行会有新 ID。 |
| stage | 当前子阶段或已确认的里程碑。 |
| state | 子阶段事件或任务状态。 |
| phase | CenterRestore 的子步骤，例如 PRECHECK、EXECUTE。取放及 lower_center 复位为空字符串。 |
| payload_state | 该条反馈中与夹持有关的证据状态。 |
| elapsed_s | 任务反馈计时，单位秒。一个轮询批次可能有多条相同时间戳。 |

## 取放与 lower_center 阶段

| stage | 含义 |
|---|---|
| ISOLATE_RUN | 分配本次运行、证据目录并获取任务占用。 |
| PREFLIGHT | 核对控制器状态和运行条件。 |
| SCAN_ID3 | 烘干机参考检测及样本一致性检查。 |
| DMP_EPIC_SCAN | DMP 取放检测。取料 ID11、放料 ID2。 |
| WAIT_STABLE | 读取机械臂反馈并确认静止。 |
| MOVE | 单点 MoveL 的准备与执行。 |
| LOWER_CENTER | 放料起始回 lower_center，当前位置已到位时可由回读确认。 |
| OPEN_PREGRASP_ADVANCE_CLOSE | 开爪、到预抓取、前伸、闭爪的取料主阶段。 |
| MOVEL_SEQUENCE | 多点笛卡尔运动及其夹爪时序。 |
| EXECUTE_PREPARED | 执行已准备的运动并等待到位。 |
| GRIP | 独立夹爪指令与延迟回读。 |
| LIFT_WITHDRAW_AND_LOWER_CENTER | 抬升、后撤、回 lower_center。 |
| SLOT2_TRANSIT_TO_ABOVE | 2 号位放料从固定途经点到最终目标正上方，使用连续逆解。 |
| GRASP_CONFIRMED | 闭爪后稳定回读符合持物判据。 |
| LIFT_WITHDRAW_CONFIRMED | Native 通报抬升及退出该路径已到位。 |
| LOWER_CENTER_CONFIRMED | Native 通报到达 lower_center。 |
| GRIPPER_RELEASE_CONFIRMED | 开度回读符合释放指令，整项放料仍等待退出与最终结果。 |
| LOWER_CENTER_MOVEL | 右臂复位的 MoveL 尝试。 |
| LOWER_CENTER_MOVEJ_RETRY | MoveL 卡住且确认旧执行结束、右臂健康静止后的一次 MoveJ 重试。 |
| HOLD_LOWER_CENTER | 取料任务正常结束。 |
| COMPLETED | 放料任务正常结束。 |
| LOWER_CENTER_REACHED | 右臂到达 lower_center。 |
| CENTER_MOVEL | 右臂直达 center 的 MoveL 尝试。 |
| CENTER_MOVEJ_RETRY | 右臂直达 center 的一次 MoveJ 重试。 |
| CENTER_REACHED | 右臂直达 center 的关节、TCP 到位回读通过。 |
| EXECUTOR_EXITED_WITHOUT_RESULT | 执行器退出时无法取得完整终态证据。 |

## 双臂转场阶段

| 功能 | 阶段 | 成功终态 |
| --- | --- | --- |
| `RAWU0-08` | `PREPARE_POSITIONS`、`TRANSFER_RESTORE_POSITIONS` | `DUAL_STOW_COMPLETED` |
| `RAWU0-09` | `VERIFY_TRANSFER_RESTORE_START`、`RETURN_TO_PREPARATION_POSITIONS` | `DUAL_TRANSFER_RECOVERY_COMPLETED` |

起点不符时 `RAWU0-09` 返回 `DIRECT_RETURN_START_POSE_MISMATCH`。业务流程按最终 Action Result 和对应终态推进。

## CenterRestore 阶段

| stage | phase 或含义 |
|---|---|
| ISOLATE_RUN、RESOURCE_READY、PREFLIGHT | 运行隔离、资源准备及预检。 |
| center_leg | PRECHECK 检查并规划到 center；EXECUTE 执行或回读确认到位。 |
| restore_leg | PRECHECK 检查并规划到已保存位；EXECUTE 执行并确认到位。 |
| CENTER_RESTORE_COMPLETED | 两段都确认完成。 |
| CENTER_ARRIVED_RESTORE_FAILED | 已到 center，返回保存位失败。 |
| FAULT | 任务失败，详细原因见 CenterRestore Result。 |

## state 与 payload_state

| state | 含义 |
|---|---|
| PREPARING、START、RUNNING | 准备、子阶段开始、任务正在运行。 |
| PASS | 当前子阶段通过。 |
| CONFIRMED | 已取得对应里程碑的回读证据。 |
| FAILED | 当前子阶段失败，最终原因见 Result。 |
| SUCCEEDED | 后端记录任务成功，业务闭环用 Action Result 确认。 |
| FAULT | 任务故障。 |
| RECOVERY_REQUIRED | 后端需核验停止与控制器健康后释放任务占用。 |
| STOPPING、STOPPED | 正在停止、已停止。 |
| REJECTED、UNKNOWN | 请求被拒绝，或无法从反馈确认任务状态。 |

`payload_state` 可见 `UNKNOWN`、`PICK_IN_PROGRESS`、`HELD_CONFIRMED`、`GRIPPER_OPEN_CONFIRMED`、`RELEASED_CONFIRMED`、`EMPTY` 或 `UNCERTAIN`。取放反馈可能同时出现任务状态和子阶段事件。收到 `GRASP_CONFIRMED / CONFIRMED` 可以登记夹持里程碑，底盘转场仍以独立交接许可为准。阶段可因泊位、版本或故障而省略。程序可以记录无法识别的新阶段，保持对已知里程碑和 Action Result 的处理。


## U0 水泥块取料

统一反馈的 `action_name` 为 `RU0F0`。目标使用 Epic 5700 的配置 ID12。

| stage | 含义 |
|---|---|
| U0_CHECK_START | 核对右臂健康、静止和工具。 |
| U0_SCAN_ID12 | 获取新鲜检测，把目标转换到 BODY，并核对夹爪朝下。 |
| U0_PREGRASP_DESCEND_CLOSE | 从上方预抓取、垂直下降、闭爪并回读。 |
| U0_GRIPPER_CLOSE_VERIFIED | 闭爪回读通过，state 为 CONFIRMED。 |
| U0_LIFT_BODY_Z | 从实际抓取到位沿 BODY Z+ 抬升 50 mm。 |
| U0_LIFT_50MM_CONFIRMED | 抬升回读通过，state 为 CONFIRMED。 |
| U0_RETURN_LOWER_CENTER | 右臂回 lower_center。 |
| U0_FETCH_COMPLETED | 全流程完成，以 Action Result 为准。 |
