# RA0F0 V2.0 · 天平料盘取料

- ROS1 Action：`/ares_r/aa0f0/fetch_hold`；消息 `ares_r_tray_fetch/FetchHoldAction` 保持原 ABI。
- Goal：`capability_version="2.0"`，唯一的 `request_id`，以及现场监督、场景就绪、空手三个确认字段。桥接到 `function-AA0F0-v2.0`，不重发状态未知的请求。
- 服务端：`roslaunch ares_r_tray_fetch fetch_hold_v2.launch`。旧 `fetch_hold.launch` 保持 V1.1；两个入口共享后端运动所有权，不共用请求台账。
- 只验证客户端存在：`rosrun ares_r_tray_fetch fetch_hold_client.py --profile formal`（不运动、不验证 Action 连通）。现场验收需由已准备的操作员显式加 `--execute`。
- 成功要求后端回报 `HELD_CONFIRMED` 且带持物会话 ID。完整 ROS 端到端及跨机通信尚待验收；原生等效来源已实机通过。
- 源码包保持 `ares_r_tray_fetch` 包名以兼容现有 Action 消息；同一个 catkin 工作空间只放一份该包。V2.0 包中仍提供旧启动文件。
