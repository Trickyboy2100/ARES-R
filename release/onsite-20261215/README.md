# A 工位与 ROS1 接口源码摘录

[交付说明](../../docs/releases/2026-12-15/README.md) · [操作与反馈判定](../../docs/releases/2026-12-15/A0.md)

本目录保留 2026 年 12 月 15 日对应的源码，供接口集成和版本核对。可在本目录用 `shasum -a 256 -c SHA256SUMS` 复查。

| 路径 | 用途 |
|---|---|
| ros1/src/ares_r_manipulation_blocks | 业务端 catkin 源码包、RunBlock Action、BusinessFeedback 消息和客户端。 |
| release/ros1/R14-TCP15/robot-runtime | 天平取放执行器、里程碑解析、ROS 桥接和模拟流程测试。 |
| src/ares_r/motion | A 工位移动、速度配置与到位判定。 |

业务端仅使用客户端包。放入已配置的 catkin 工作空间后构建，加载该工作空间的环境，再查询目录。请求状态的本机查询与开发诊断仅供工控机使用。

机器人端文件依赖完整后端、站点绑定和控制器运行环境。此摘录不用于独立部署。现场配置、含控制器地址的专用实现、厂商依赖、二进制和逐次记录均未收入。
