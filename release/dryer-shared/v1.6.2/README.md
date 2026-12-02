# B工位六取六放 · V1.6.2

2026-12-02发布。V1.6.2是现场V1.6.1运动实现的功能墙接入版，不改变运动路径、速度、检测策略、偏置或工具标定。现场最新程序为实施基线；`site/`是独立源码快照，不能直接覆盖其他生产工作树。

## 使用

打开 `http://192.168.99.32:8765/demo-console`，选择原生启动，按取/放和泊位选择功能，核对准备条件后点击启动。交付模式与开发模式均显示12个原生入口，默认V1.6.2。选择卡片、刷新页面、重启服务均不启动动作。运行在后端，关闭网页不取消任务。

|泊位|站位|取|放|当前记录范围|
|---|---|---|---|---|
|1 左上|B1|AB1F1|AB1P1|左列特化，共用实现与无运动测试；完整当前版本实机待验收|
|2 上中|B2|AB2F2|AB2P2|上层预放置路径已实现；当前泊位完整实机待验收|
|3 右上|B3|AB3F3|AB3P3|同上|
|4 左下|B1|AB1F4|AB1P4|实测暴露IK连续性与控制器错误；细分修复经无运动回放，未完成新一轮完整验收|
|5 下中|B2|AB2F5|AB2P5|历史完整取放成功，V1.0保留；当前版本与新lower_center待复验|
|6 右下|B3|AB3F6|AB3P6|V1.5两轮完整取放成功；当前lower_center下调后待复验|

“原生入口可用”是已接入可启动，不等于所有泊位均已实机验收。没有统一加Golden，也没有把当前版本标为ROS已交付。既有ROS Action和旧接口保持，当前ROS物理启动仍未开放。

终端入口继续使用同一母程序：

```bash
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/dryer_slot.py --action F --slot 5 --execute
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/dryer_slot.py --action P --slot 5 --execute
```

`--slot`为1–6，`F`取、`P`放。取料前空手且该泊位有料；放料前持物且泊位为空。原有`dryer F 5`等命令不变。单次脚本无`--execute`仍会扫描，不是纯离线模式。

## 固定流程及参数

- 取：当前位姿新鲜ID3 → 张开40% → 后撤55mm预抓取 → 前伸55mm → 闭爪确认 → 上抬70mm、后撤100mm → `right/lower_center`持物结束。
- 放：先确保/移动到lower_center → 新鲜ID3 → 预放置 → 下降70mm → 松爪40% → 后撤55mm → lower_center结束。
- 左列1、4：抬升后后撤100mm并向BODY右侧100mm，过程中夹爪朝向BODY左前方；放置使用对应斜向让位点，再恢复抓取朝向并进入泊位。
- 上层2、3：放置先到上方70mm、后撤100mm的让位点，再前伸、下降。
- MoveL 100mm/s；ServoJ保留当前时间参数；关节静止阈值0.1°；终点3mm；夹爪回读至少等待0.5s。
- ID3最近3次请求内寻找最新有效结果与先前结果匹配，5mm/2°，最多6次新鲜请求，采用最新匹配观测。失败/重复观测不能冒充新鲜数据。
- 当前lower_center：BODY约 `[358.316572,-90.002185,897.827616] mm`，版本`1796204795858416720`。本次接入没有再调整姿态。

偏置来自`site/worklog/runtime/operations/state.json`的dryer槽位注册表；工具、安装变换、保存姿态来自`site/config/`。运行时读取现场有效配置，发布快照用于复现；它不是运行时强制回退旧标定的门禁。

## 功能墙接入和监控

`wall/console_adapter.py`复用当前canonical Console的授权、任务归属、子进程和停止机制，调用唯一`dryer_slot.py`。增加任务归属token传递，避免自己的子任务被Console占用检查阻止。直接MoveL流程不额外启动cuRobo资源准备。

每次独立证据目录`worklog/evidence/demo-console/<run_id>/`包含定义、授权、日志；`business/`包含检测、目标、阶段计时与结果。真实序列段通过plan_id关联`manual-pose/<plan_id>/execute/segment-N-*`，展示PREGRASP、ADVANCE_GRASP、预放置、下降、后撤等阶段和原始日志。

成功必须有对应功能的终态结果，不能仅凭子进程退出0。失败保留真实阶段及错误码；`983072`不擅自解释成碰撞或越界。停止时终止本次子进程组、调用统一停止，若进程/运动状态/原生锁未确认释放，保留RECOVERY_REQUIRED；不自动复位控制器或续跑，不自动更改持物登记。

## 部署与回退

现场仍使用现有`ares-r-backend.service`、`ares-r-webui.service`。只更新4个文件：既有dryer wall的console_adapter.py、共用dryer_actions.py、demo_wall.js、demo_wall_catalog.json；没有替换canonical后端或生产工作树。

部署前完整备份和逐文件哈希比较；空闲检查后仅重启后端。回滚文件与manifest保存于`worklog/evidence/dryer-wall-deploy/1796215083671492353`（上一次完整接入备份为`1796213818406447005`）。`wall/deploy_checked.py`记录本次部署逻辑；再次使用必须重新生成当前哈希清单，不应直接复用旧清单。

## 证据与验收边界

- 完整备份5204个文件，Mac逐项SHA256校验全部通过。
- 6号位V1.5两个完整周期96.452s、93.979s；优化前两个周期143.306s、143.858s。扫描仍需要多次曝光；不宣称全流程所有等待均小于1s。
- 当前左列仍有已记录的控制器错误：一次控制器IK返回成功，但FK回算目标残差约49mm；不能把已有成功记录当成该问题已经消除。此次归档/接入没有修改这项运动行为。
- 本轮12分支模拟、槽位几何、检测策略、错误记录、token传递、Console成功/失败/停止/缺失结果、功能墙两模式与版本选择测试通过；部署后只读核验12个入口和服务，无实机动作。

原始SDK、二进制、运行证据及部署前后状态保存在私有仓库`ARES-R-runtime-private`的`dryer-shared/v1.6.2/`。公开源码快照不包含SDK库或私有原始点云。基础模型/既有运行依赖另见V1.0私有归档。详见[版本信息](VERSION.json)和[历史运行索引](EVIDENCE_INDEX.json)。
