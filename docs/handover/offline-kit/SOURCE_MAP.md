# 源码、合同与证据对应表

本表说明离线包依赖或参考的仓库内容，以及每项内容实际能证明的范围。路径相对仓库根目录。这里的源码核查不意味着已对所有历史脚本重新执行测试或实机验证。

## 功能登记与既有封装

| 位置 | 已有事实 | 使用边界 |
| --- | --- | --- |
| [block_registry.json](../../../release/ros1-business-blocks/block_registry.json) | 业务ID、类型、参数来源、SHA和状态 | 来源未绑定的项不能当作完整样例 |
| [RunBlock.action](../../../release/ros1-business-blocks/ros/ares_r_manipulation_blocks/action/RunBlock.action) | 请求ID、功能/版本、目标、payload；阶段反馈与结果 | 本轮不修改已交付消息结构 |
| [blocks/action_transport.py](../../../release/ros1-business-blocks/blocks/action_transport.py) | ROS到canonical的桥接边界 | 离线kit不启动该现场通信链 |
| [blocks/contracts.py](../../../release/ros1-business-blocks/blocks/contracts.py) | 阶段顺序、来源SHA检查、证据顺序检查 | 当前取料合同固定含LIFT230；不是任意工艺生成器 |
| [blocks/runner.py](../../../release/ros1-business-blocks/blocks/runner.py) | OFFLINE adapter、PayloadSessions、阶段与取消处理 | 明确拒绝非OFFLINE adapter；不承担生产任务所有权 |
| [blocks/replay_jobs.py](../../../release/ros1-business-blocks/blocks/replay_jobs.py) | 重复请求、冲突、停止与重启不确定状态的持久化模型 | 不实现真实物理命令重试 |

`release/ros1-business-blocks/README.md` 保留早期11项能力介绍，登记表已包含后续六槽条目。功能数量及可用状态应以当前登记数据和逐项来源核查为准，不能只读取历史README的一句话。

## 坐标与六槽配置

| 位置 | 已有实现 | 注意事项 |
| --- | --- | --- |
| [src/ares_r/offset_frames.py](../../../src/ares_r/offset_frames.py) | `offset_context()`、`convert_offset()`；BODY/DETECTION转换 | 明确 `detection_frame_is_tcp_frame=False`；nominal轴来自既有现场约定 |
| [src/ares_r/motion/grasp.py](../../../src/ares_r/motion/grasp.py) | 检测profile、输出frame、approach方向、grasp/pregrasp构造 | 不能仅凭frame检查就推导检测是否为对象原点 |
| [blocks/dryer_slots.py](../../../release/ros1-business-blocks/blocks/dryer_slots.py) | `bind_target()`、`read_target()`、`assert_binding_current()` | 只生成准备结果，绑定epoch/base/config，不执行运动 |
| [DRYER_SLOTS.md](../../../release/ros1-business-blocks/DRYER_SLOTS.md) | 六槽ID、WebUI规范来源和坐标链说明 | 十二入口登记不等于十二项实机验收 |
| [ros_dryer_tasks.json模板](../../../release/ros1-business-blocks/profiles/templates/ros_dryer_tasks.json) | 各槽取/放动作参数空模板 | null表示未配置，不能替换为猜测值 |
| [test_dryer_slots.py](../../../release/ros1-business-blocks/tests/test_dryer_slots.py) | 旋转、偏置、过期绑定、配置变化、不可重复输出等测试 | 使用合成输入，不证明现场角点检测正确 |

现场规范偏置来源是 `worklog/runtime/operations/state.json` 中的 `dryer.slots`，动作参数来源是 `config/ros_dryer_tasks.json`。本轮不从现场读取这两个文件；未来导入副本必须保留来源与版本。

## 持物交接与释放后失败

| 位置 | 已有实现 | 限制 |
| --- | --- | --- |
| [blocks/payload_binding.py](../../../release/ros1-business-blocks/blocks/payload_binding.py) | 原抓取证据、新鲜夹爪读数、工具/几何版本核对 | 不能单独证明所有新对象夹持可靠 |
| [blocks/live_payload.py](../../../release/ros1-business-blocks/blocks/live_payload.py) | 复用现场SDK读取工具，绑定准备包与持物几何 | 仍固定右臂与部分现场文件名；本轮禁止调用 |
| [blocks/place_runtime.py](../../../release/ros1-business-blocks/blocks/place_runtime.py) | `execute_with_payload()`给放置规划传入持物几何；释放确认即保存状态 | live委派边界，离线示例仅通过注入执行器测试复用语义 |
| [test_place_runtime.py](../../../release/ros1-business-blocks/tests/test_place_runtime.py) | `test_retreat_fault_does_not_erase_confirmed_release`等 | 合成执行器，不是实际退出运动 |
| [test_payload_binding.py](../../../release/ros1-business-blocks/tests/test_payload_binding.py) | 过期读数、工具改变、原证据缺失等拒绝行为 | 证明合同检查，不证明新场景感知或抓取 |

当前PayloadSessions结构绑定object_type、tool_revision、geometry_revision和证据。通用交接中对真实夹持变换、抓法分支和目的工艺兼容条件的强制字段仍需后续完善；文档不能将其描述为已经完整实现。

## 真实历史记录与合成测试分开阅读

[site-20261113-L04](../../../release/ros1-business-blocks/site-20261113-L04/) 包含历史称上筛网放置的参数、脚本、manifest及执行记录。其 `evidence/result.json` 记录 `PLACE_CENTER_COMPLETE`、实际放置与回center状态；这些是历史现场证据，不是本轮运行结果。

该归档 `MANIFEST.json` 同时明确记录 `runtime_parameter_sha_recorded=false`：原始运行没有冻结参数SHA，归档采用当时文件及时间关系说明来源。应保留这一限制，不能将事后归档SHA描述成运行时绑定证明。

`tests/`中的注入事件、虚拟夹爪反馈、合成坐标和故障用例，只用于验证代码在指定输入下的行为。新回放报告应列出测试来源，不能把所有“PASS”合并成同一种实机验收。

## 现有手册与后续设计

| 文档 | 用途 |
| --- | --- |
| [功能手册入口](../../demo-handbook/README.md) | 功能目录与当前入口 |
| [抓取与放置交接](../../demo-handbook/06-handover.md) | extraction/carry/entry、槽位与并行边界；部分明确为拟统一合同 |
| [从原生到ROS交付](../../demo-handbook/07-delivery.md) | 原生验收、ROS封装、版本证据与跨机通信分别记录 |
| [AA0F0验收记录](../../function-validation/records/AA0F0.md) | 对应版本功能证据；不应转移给新对象 |
| [AA0P0验收记录](../../function-validation/records/AA0P0.md) | 对应版本放料资料 |

本轮离线包新增的工具位于 `tools/function_authoring/`。工具文档与schema应在同一提交中更新；命令行为以该提交的代码、`--help`及测试结果为准。设计目标与尚未实现部分见[DESIGN.md](DESIGN.md)。

`schema.json`描述草稿外壳；实际校验由 `kit.py`执行，包含来源存在/SHA、模板真实字段白名单、有限数值及非执行状态等条件。不能只用一个通用JSON Schema工具通过外壳检查，就声称完成了同等验证。
