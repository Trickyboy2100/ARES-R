# ROS Demo02 · 双臂center往返

Action `/ares_r/dual_center_restore`，包 `ares_r_dual_center_restore`。
CenterRestore.action字段与Demo01相同，原接口和执行器保持不变。

两阶段：双臂到各自center；都确认到位后，重新扫描/规划，双臂到各自保存姿态。
`CAPTURE_START`冻结双臂起点；`SAVED_POSE_REF`使用`dual/front_high`，右侧引用已保存右前高位、左侧按实际工具TCP镜像生成。目标在首次运动前冻结。底盘不移动。

标签ROS、Utility；delivered=false。软件已补齐，现场预检尚未通过，不能称为可实机执行版本。

## 实现

- 复用现有LocalSceneService、persistent cuRobo和native retiming；GPU由同一服务顺序求解，不创建第二套算法。
- 两臂轨迹统一到80ms时间轴，在同步时刻和半采样点复查双臂互碰、自碰和环境几何。
- 每侧独立SDK进程；两侧ready后共同CLOCK_MONOTONIC启动屏障，任意故障写共享停止锁存，取消/父进程消失均退出和关闭servo。
- 双臂均获得关节及TCP到位证明才能进入下一阶段或成功。每阶段新的场景、状态、工具及原生文件哈希绑定。
- 初次测试上限0.08rad/s、0.10rad/s²，保留控制器、deadline、tracking和软限位检查。这是待现场验证的双臂测试配置，不冒充已commissioned或delivered。

## 现场准备

独立包内执行`python3 install_site.py --apply`，会备份并增加Console候选，不自动运动。
使用`run_block.py --goal goal.json --output 新目录`只做规划；加`--execute`才执行，必须通过三项现场确认字段。
`preflight_native_pair.py --phase 某个准备目录`只检查双控制器ready，永远不创建启动gate，不使能servo。
只有现场编译、真实双向规划、成对路径校验和无运动arming检查都通过后，才能记录`worklog/runtime/demo02/readiness.json`为`planning_preflight_passed=true`。此前页面启动禁用。

首次测试不等于交付。实机完成后仍须明确确认才添加Delivered。

本地8项任务合同/双native替身测试通过；ROS独立11328 master上此前7项通信测试通过。新版Linux原生链接、真实left cuRobo场景及两阶段联调仍待现场连通验证。
