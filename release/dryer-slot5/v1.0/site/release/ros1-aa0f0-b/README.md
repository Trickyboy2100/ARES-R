# ROS · RA0F0-B V1.1

功能：ID1新鲜检测 → 偏置预抓取 → 前伸 → 闭爪 → 连续抬升230mm → 持物HOLD。此版本不做抬升后夹爪回读或场景验证。

启动条件：右臂先位于 `right/front_right_high_axes_aligned`，空手、料盘在天平夹具中、5700 ID1可检测、底盘及左臂静止。原生V1.1已实机通过；ROS完整运动复测另行登记。

ROS1 Noetic，Action：`/ares_r/aa0f0_b/fetch_hold`，类型 `ares_r_tray_fetch/FetchHoldAction`。源码放入catkin工作空间src并编译，使用现有ROS Master，业务电脑直接ROS通信，不需要SSH。

```bash
catkin_make
source devel/setup.bash
```

机器人端启动桥接，连接现有canonical后端，不自启任务：

```bash
roslaunch ares_r_tray_fetch fetch_hold.launch base_url:=http://127.0.0.1:8765
```

客户端设置可双向访问的ROS网络地址后调用：

```bash
export ROS_MASTER_URI=http://192.168.99.32:11321
export ROS_IP=<客户端局域网IP>
rosrun ares_r_tray_fetch fetch_hold_client.py        # 说明，不运动
rosrun ares_r_tray_fetch fetch_hold_client.py --execute
```

`--execute`表示上述条件与现场监督均已确认。Goal包含request_id、固定capability_version="1.1"及三个准备确认布尔字段。反馈返回run_id/阶段/状态/耗时；成功返回HELD_CONFIRMED、payload_session_id和证据路径。

Action cancel只停止绑定的同一run_id/request_id。相同request_id持久去重，重启后未知任务不重发；网络超时不自动重发；客户端关闭不等于后台停止。取消或异常后先查任务状态，不自动继续。软件停止不能替代物理急停。

交付包仅含ROS源码，不含SDK、模型、点云或凭据；复用机器人既有canonical执行链。原Golden、V1.0及旧ROS接口不变。
