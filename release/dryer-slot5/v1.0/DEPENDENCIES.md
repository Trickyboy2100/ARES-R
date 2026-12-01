# V1.0 依赖与恢复说明

## 调用链

`AB2F5/AB2P5 → dryer_slot → dryer_actions → canonical RPC 127.0.0.1:8766 → manual_pose_backend / saved_pose_controls → scripts/run_manual_pose.py → dual_center_restore.live.LiveProvider → native/jaka_manual_pose`。

夹爪经 `manual_gripper → SerialGripper`；起点回读经 `mirror_native → native/jaka_joint_mirror`；抬升后撤经 `withdraw.cpp → native/jaka_motion_session.cpp`共用状态检查和JAKA ServoJ。

当前取放采用MoveL和ServoJ，不调用cuRobo求解。共享后端仍导入规划模块并加载FK/URDF，因此这些依赖仍需保留。

## 公共快照

`site/`保存现场 src、scripts、config、native源码、deploy、demos、release、tasks、schemes、ros1 及实验入口。为保留动态导入链，本快照包含共享后端的配套源码，不代表这些其他功能此次重新验收。

关键参数为 `config/system.json`、`robot_world.json`、`jaka_mini2_motion.site.json`、`manual_saved_poses.json`、`arm_pose_registry.json`、`named_poses.json`、`robot_collision_model.json`、`scene_aware_motion.json`、`slam_localization_policy.json`、`tray_to_groove_v2.json`、`worklog/runtime/operations/state.json`及实验目录的`slot_parameters.json`。

旧FK标定文件位于 `worklog/evidence/2026-09-20-p2-collision-model/`；运行TCP以控制器实际工具3回读为准，不把历史FK工具记录当成新TCP数值写回控制器。

## 私有包内容

- `private-runtime/site/native/`：现用原生二进制；同目录实验路径下包含`withdraw`。
- `private-runtime/libjakaAPI.so`、`jkrc.so`及`sdk-headers/`：实际运行的厂商库和v2.2.2头文件，哈希逐文件记录。
- `private-runtime/ares-r-curobo-assets/`：当前模型、URDF、mesh、机器人YAML。
- `evidence/`：完整本次取放、失败、循环记录和成功时期入口原件。
- `site/`：与公开快照相同的现场源码及参数。

SDK原件保存在私有仓库用于项目依赖保全；没有将再分发许可不明的厂商库公开发布。

## 恢复约定

这是现场运行树快照，不是便携容器。首次部署到另一台机器时，在独立目录展开源码并恢复依赖，先完成无运动验证，再接入设备。不要覆盖现有工作树或直接回灌旧运行状态。

1. 对照`manifest.json`验证私有包文件；复制`site/`到独立部署根目录，叠加`private-runtime/site/`中的原生二进制。
2. 保留或配置`/home/yikun/JAKA/lib/libjakaAPI.so`为本包记录的库。运行前设置`LD_LIBRARY_PATH=/home/yikun/JAKA/lib`；不能误用上一级旧库。`check_native`当前明确核对该路径，迁移路径需同步检查逻辑。
3. 模型默认位置为`/home/yikun/ares-r-curobo-assets/`；若迁移，明确更新`config/robot_collision_model.json`的`asset_root`及`system.json`的模型/解释器路径。文件哈希绑定必须重新准备，旧prepared文件不能直接执行。
4. Python版本见`environment.json`。`pip-freeze.txt`是现机完整环境清单，`requirements-site.txt`仅把本地pyserial wheel URL转换为`pyserial==3.5`。其中`nvidia-curobo==0.0+ares.8e734f3`是现场私有版本，不能假定PyPI可下载；当前MoveL路径不启动cuRobo worker。Python环境不包含在压缩包内。
5. 当前动作需要Epic服务/ID3模板、JAKA控制器、夹爪串口和AMR只读状态接口。厂商相机PC上的Epic方案以及控制器固件没有包含在`.32`文件快照内；保留对应设备配置。配置中的IP与串口是现场值。
6. `worklog/runtime/operations/state.json`为冻结参数来源，已有运行树只合并所需泊位偏置与策略；不覆盖当前占用/运行登记。`right/low_center`从`manual_saved_poses.json`恢复。
7. 后端启动入口为`PYTHONPATH=src .venv/bin/python scripts/run_canonical_backend.py --host 127.0.0.1 --port 8766`。`deploy/`保存的是原有模板，路径须按新部署目录核对；本次没有重启服务。

## 原生编译参考

现有二进制已私有保全，可先核对动态链接而不连接控制器：

```bash
LD_LIBRARY_PATH=/home/yikun/JAKA/lib ldd -r experiments/dryer-slot-probe-20261201/withdraw
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/AB2F5.py --check-runtime
```

构建withdraw（在部署根目录，SDK头文件为本包保全版本）：

```bash
g++ -std=c++17 -O2 experiments/dryer-slot-probe-20261201/withdraw.cpp   -I"/home/yikun/ws/SDK v2.2.2/04 Linux/c&c++/inc_of_c++"   -L/home/yikun/JAKA/lib -Wl,--disable-new-dtags,-rpath,/home/yikun/JAKA/lib   -Wl,-z,now -ljakaAPI -pthread -o experiments/dryer-slot-probe-20261201/withdraw
```

无运动回归命令为`.venv/bin/python experiments/dryer-slot-probe-20261201/test_shared_slots.py`。本次额外验证冻结后端与MoveL Provider构造，阻断socket连接及子进程，结果见`offline-snapshot-test.json`。
