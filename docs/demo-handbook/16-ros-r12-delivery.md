# ROS1 R12 · 16 项功能块交付

2026-12-10。R12 包含既有 12 项烘干机取放、2 项右臂复位，以及实机通过的 `RAWU0-08` 和 `RAWU0-09`。ROS Action、反馈话题和消息定义沿用 R7。Demo01 继续使用独立的 `/ares_r/center_restore`。

## 工控机启动

```bash
source /opt/ros/noetic/setup.bash
source /home/yikun/ARES-R-RC1-20261019/release/ros1/R12/catkin_ws/devel/setup.bash
export ROS_MASTER_URI=http://127.0.0.1:11321
export ROS_IP=192.168.99.32

rosrun ares_r_manipulation_blocks run_block.py --list
```

执行时将 `--list` 换成功能编号。旧 `dryer_run.py` 使用同样的编号和版本。

| 烘干机泊位 | 取 | 放 |
| --- | --- | --- |
| 1 · 上左 | `RB1F1` | `RB1P1` |
| 2 · 上中 | `RB2F2` | `RB2P2` |
| 3 · 上右 | `RB3F3` | `RB3P3` |
| 4 · 下左 | `RB1F4` | `RB1P4` |
| 5 · 下中 | `RB2F5` | `RB2P5` |
| 6 · 下右 | `RB3F6` | `RB3P6` |

| 功能编号 | 动作 | Goal 版本 | 成功终态 |
| --- | --- | --- | --- |
| `RAWU0-06` | 右臂回 `lower_center` | `RIGHT_LOWER_CENTER_RESET_V1` | `LOWER_CENTER_REACHED` |
| `RAWU0-07` | 右臂直达 `center` | `RIGHT_CENTER_DIRECT_RESET_V1` | `CENTER_REACHED` |
| `RAWU0-08` | 转移前双臂收臂 | `DUAL_TRANSFER_DIRECT_V2` | `DUAL_STOW_COMPLETED` |
| `RAWU0-09` | 转移后双臂恢复 | `DUAL_TRANSFER_RETURN_DIRECT_V2` | `DUAL_TRANSFER_RECOVERY_COMPLETED` |

## 双臂转场

`RAWU0-08` 先把左臂送到 `left/front_high`、右臂送到 `right/lower_center`。两侧到位后立即继续，分别到 `left/transfer_restore_reference`、`right/transfer_restore_body_aligned`。四次到位回读全部通过才完成收臂。

`RAWU0-09` 要求两臂都在各自的转场恢复位，核对工具和 TCP。任一侧不符合起点条件时回报 `DIRECT_RETURN_START_POSE_MISMATCH`，保持当前位置。通过后执行一段，左臂回前高位，右臂回 `lower_center`，两侧均验收到位后结束。

两项复用 JAKA 直达、双臂路径检查和实际到位回读。MoveL 请求速度 150 mm/s，MoveJ 请求速度 0.3 rad/s。现场执行时双臂空手，底盘保持静止。上位业务程序单独下发底盘导航。

| 实机结果 | 工控机证据目录名 |
| --- | --- |
| `RAWU0-08` 成功，两段、四次到位通过 | `44aafae9500d49878e6704741b7de985` |
| `RAWU0-09` 成功，单段、两次到位通过 | `2f80a83b628b4d5b8e2858a0e8bf171d` |

两条证据目录位于现场 `worklog/evidence/demo-console/`。原生执行证据见 `native-run/result.json`，ROS 后端终态见 `slot-terminal.json`。

## 业务系统接入与源码

业务软件直接调用 `/ares_r/dryer/run_block`。使用 `BLOCKS.json` 中的 `block_id`、`expected_profile_revision`、`target_id_or_slot_id`，每次新任务分配 `request_id`。以最终 Action Result 推进业务，统一反馈见 [ROS Feedback 接口与状态](12-ros-feedback.md)。

| 文件 | 工控机位置 |
| --- | --- |
| ROS 客户端源码 | `/home/yikun/ARES-R-RC1-20261019/release/ros1/R12/catkin_ws/src/ares_r_manipulation_blocks` |
| 16 项配置清单 | `/home/yikun/ARES-R-RC1-20261019/release/ros1/R12/catkin_ws/BLOCKS.json` |
| 甲方 ROS 源码 ZIP | `/home/yikun/ARES-R-RC1-20261019/release/ros1/R12/ARES-R_ROS1_20261210_R12_16Blocks_Source.zip` |
| 现场机器人后端与 ROS 桥接源码 | `/home/yikun/ARES-R-RC1-20261019/release/ros1/R12/robot-runtime`，双臂实现为 `backend/dual_transfer_direct.py` |

ZIP SHA256 `3c709d26db0631ac86836fe0330024890149a83f74ae280985598e4e907377b9`。
