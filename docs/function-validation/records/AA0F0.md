# AA0F0 / RA0F0 · 料盘天平抓取并持稳

2026-11-19：正式 AA0F0 V2.0 采用独立的零偏置配置，等效复制 AA0F0-B V1.4。来源运行 `e2ede7bef25a42faa2a24c81abb50cd6` 在新 TCP 3 下通过：接触与抬升均有到位记录，结果 `HELD_CONFIRMED`。正式别名及 RA0F0 V2.0 Action 尚未独立实机复测；不要把原生结果计为 ROS 验收。旧正版 AA0F0 V1.0（`function-AA0F0-v1.0`）的成功运行是 `be74bc64f77e46d48035d3d405af2482`。下文保留历史过程。

首次记录 2026-11-18，attempt `AA0F0-20261118-001`。

## 功能合同

A0料盘天平工位、右臂、底盘静止、左臂保持。Epic space2/config1/camera1，命令 `320,2,1,1,1,0`。

计划流程为新鲜识别与场景→55mm预抓取→夹爪40%→接近→闭合与验证→抬升230mm→HOLD_CONFIRMED。功能在持物状态结束，后续放置由独立功能调用。

原生AA0F0、ROS RA0F0；旧业务注册ID为P02，block_id为pick.scale.tray.v1。当前参数来源为 `demos/right_arm_grasp_place_roundtrip_v1/parameters.json` 与原位抓放source_parameters，两份SHA一致 `8baa66f958bceaa4d06c039a2df9fb6739587b5a583cd260fb41e61ea2ce7e2f`。

## 本次检查结果

| 检查 | 结果 |
|---|---|
| .32连接 | 192.168.99.32直连成功 |
| 当前任务 | 读取时SUCCEEDED、running=false |
| 5700通信 | TCP连通，尚未发送检测命令 |
| runner源代码 | SHA a865c405ceceb0c94a3d532ad70f5cd770ce54c81789ac9bdd88c10f2aef7b20，与现有HOLD补丁源绑定一致 |
| 独立HOLD适配模块 | 补丁应用和加载通过，结果SHA 78aa2c3038c2c05602c010d9db87b1af608537759b86887a94f126b3a7f5152b |
| 当前Console独立入口 | 尚未绑定AA0F0 |
| 新鲜识别/规划 | NOT_STARTED |
| 原生实机/ROS实机 | NOT_STARTED |

现有原生backend的hold_after_lift只接入筛网任务。料盘HOLD适配位于 `release/ros1-business-blocks/blocks/tray_hold.py`，当前Business入口尚未作为本任务发布。

## 需要保留的版本差异

- AA0F0-03为历史100mm抬升HOLD。
- AA0F0-02为230mm抬升并原位放回/回center的测试分支。
- AA0F0需要独立230mm抬升HOLD出口，使用相应适配并复用现有成功执行段。
- 当前V23补偿为关闭，任务平移偏置为0；历史−10°不能未经核对重新加入。
- 当前预抓取55mm、夹爪raw400、抬升请求0.20rad/s、接近请求0.05rad/s。实际仍受既有site/native约束；本次未改参数。

## 后续逐项填写

| 阶段 | run_id / artifact | 实际结果 | 耗时 |
|---|---|---|---|
| 当前工具、对象与工位确认 | 待记录 | 未开始 | — |
| 识别与目标BODY位姿 | 待记录 | 未开始 | — |
| scene与预抓取/接触/抬升规划 | 待记录 | 未开始 | — |
| 原生预抓取/接近/闭爪/抬升/HOLD | 待记录 | 未开始 | — |
| ROS反馈、结果与取消 | 待记录 | 未开始 | — |
| ROS完整实机与业务电脑调用 | 待记录 | 未开始 | — |
| 交付包与SHA | 待记录 | 未开始 | — |

当前实际起点/终点TCP和关节均未采样，保持空值；本次未进行运动。完整过程按总账attempts追加。

## 现场原生接线更新

function-AA0F0已注册；新增Console扩展复用现场Business P02的HOLD适配、Fresh准备和Native执行。当前为原生开发验收，ROS与Delivered均未改为通过。

后端启动器备份在 `worklog/preservation/2026-11-18-AA0F0-native-1794969492964206000`。

用户已授权本次原生实机测试。实际只读起点获取失败：SDK登录右臂192.168.99.101返回-1，10000/10004端口拒绝连接；左臂读取端口超时，相机5700连通。检测、规划和运动均未启动，当前状态WAITING_CONTROLLER_CONNECTIVITY。

待控制器连接恢复后继续同一次授权测试。原生成功后先记录证据和更新原生标签，再说明ROS封装及ROS实测步骤并停止，等待后续指令。两种调用方式均成功后再标记Delivered并开放交付模式。

## 首次启动结果 · 113a7a38c2fb4c768a80b0fff45e7b15

IP/MAC绑定修正后右臂SDK和Native只读快照均正常，工具3、errcode0、上电使能，无碰撞限位。随后按用户授权启动AA0F0原生测试。

| 实际阶段 | 结果 | 秒 |
|---|---|---|
| 夹爪运行预检 | PASS | 0.0242 |
| planner初始化，无solve | PASS | 15.2959 |
| 原子观测的左臂状态读取 | FAIL，left login failed (-1) | 131.2906 |
| 整体准备 | FAILED_NO_MOTION | 131.3164 |
| 预抓取/接触/抬升/持稳 | 未执行 | — |

现有观测模块在检测前读取左右臂，未提供直接省略左臂的执行模式。需恢复左臂状态来源或实现经过验证的独立合同后再继续。首次失败与原生完整成功、ROS实机、Delivered分别登记，当前均未新增通过标签。

现场目录为 `worklog/evidence/demo-console/113a7a38c2fb4c768a80b0fff45e7b15`，准备目录为 `worklog/evidence/demo-runs/right_arm_tray_fetch_hold_v1/113a7a38c2fb4c768a80b0fff45e7b15`。

## 第二次启动 · 61d2663cbc4f4d1cb3220a22b5253e4e

双臂健康与Native锁复核通过后复位第一次失败占用，再用新request_id、新目录重新开始。

准备约1.301s，夹爪预检0.034s，planner热初始化0.448s；观测子命令失败1.266s。未进入Native打包或运动。capture.log和failure.json为空，已单独登记证据缺口。磁盘383GB可用，写入探测正常。

后续端口检查确认双臂10004均开放，相机5700拒绝连接。当前等待启动5700服务，再继续新鲜观测。未新增原生通过、ROS通过或Delivered标签。

## 原生实机成功 · be74bc64f77e46d48035d3d405af2482

2026-11-18，双臂与5700恢复后，AA0F0完成独立抓取并抬升持稳。终态SUCCEEDED / HELD_CONFIRMED，抓取验证PASS，实际抬升230.060mm。三个运动段均有target_reached、servo_disabled code0及实际关节/TCP回读。

总用时117.54s。准备57.66s，其中观测23.95s、planner初始化16.29s（与观测重叠）、接触几何2.41s、预抓取规划22.86s、抬升几何8.06s。规划阶段wall time包含外围工作，不能直接当作cuRobo solve时间。

预抓取13.02s、接近10.52s、闭爪0.41s、抬前验证3.51s、抬升12.52s、抬后验证10.72s。BODY TCP初始XYZ约[0.43999,-0.38445,1.60488]m，最终约[0.68533,-0.15900,1.20295]m。夹爪连续读回37/37/37，持物会话e042f309d5a74973a2922cd630bbb7aa。

标记当前原生版本Golden。ROS实机与Delivered仍待完成；交付模式开放状态等ROS复测通过后再更新。本轮结束保持持物，不执行后续运动。

下一步先审阅本次目标/偏置/夹持与末状态，然后绑定RA0F0到同一个执行器，完成ROS非运动通信/取消/结果验证，再由新的明确启动执行ROS实机复测。ROS取料复测需要先安排物体回原位与空手起始条件；当前持物状态须先由现场确认处理方式。

## 手动第四次启动 · a49ac241e884420b90f79e06e4aaa2eb

观测约1.229s失败，Epic 192.168.99.199:5700返回Connection refused。左右臂读取成功，未进入接触IK、规划或Native运动。并行planner初始化12.704s结束后整体准备退出，总计12.739s。

网页原先误显示“目标位姿求解失败”，原因是按任意IK字样匹配了traceback中尚未执行的CONTACT_GEOMETRY_IK源码行。已新增观测失败分类并收紧IK错误匹配；完整原始错误保留。该次失败不撤销上一轮原生Golden验证，也不新增ROS或Delivered通过。机器人当前是否空手及物体复位状态需由现场确认；未自动重启任务。

证据：`worklog/evidence/2026-11-18-AA0F0/manual-observation-failure.json`。

随后现场确认5700已启动、料盘已放回、右臂空手。5700端口复核开放，失败任务经无运动recover恢复RESET_READY。上一轮持物会话先完整备份数据库，再依据人工确认登记RELEASED_MANUAL_CONFIRMED，保留原抓取证据与人工确认来源；无活动持物会话。未自动执行新任务。

## 第五次成功与第六次启动失败

ca82437890ec4fe2a43e8b041345be7c再次完成抓取并抬升230.054mm，65.419s执行后HELD_CONFIRMED；准备55.060s。随后a3fd870ae91a4d14b549058db4131b6b识别/解算/规划全部通过，55.296s准备后才发现上一轮持物会话，约60.600s退出，本次没有运动。现场确认已人工放回并空手，已先备份数据库再登记第二次人工释放。

最近成功抓取：BODY目标[0.685257,-0.160744,0.973039]m；实际接触位置[0.685387,-0.159427,0.972733]m。实际减目标[+0.130,+1.316,-0.306]mm。当前接近前向轴为TCP+Z，目标本来向上2.4003°，实际向上2.4004°，姿态差约0.00768°。右上偏移的实物误差不能由这些控制器数据独立验证；未修改工具或添加补偿。

修复将持物/5700检查前置到启动与准备开始，保留执行器最终检查；未运动的准备故障不发控制器abort，报告FAULT/PREPARATION_FAILED_NO_MOTION；可能进入执行的故障仍停止并保持RECOVERY_REQUIRED；半写入监控JSON不终止任务。不自动删除持物会话，不重试运动。原Golden执行器、轨迹、偏置不变。当前仅AA0F0接入此通用预检，其他入口不可据此声称已全部修复。

现场19项相关回归通过，部署后无运动预检提示5700未开启，当前STOPPED/running=false。本地旧Console套件25项中22项通过、3项既存不一致（旧别名映射、目录条目数、筛网named_poses pin），未通过放宽pin修复。详见同目录repeat-robustness-and-grasp-alignment.json。
