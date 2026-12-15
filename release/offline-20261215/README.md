# ARES-R · 示教、偏置与离线验证工具

2026-12-15 · [A 工位 ROS1 交付说明](../../docs/releases/2026-12-15/README.md) · [ROS1 客户端](../onsite-20261215/README.md)

## 在本机试用示教工作台

在本目录打开终端，使用装有 NumPy、SciPy 的 Python 3 环境。下面的预览只监听回环地址，用独立的 SQLite 文件保存演练会话。合成坐标只用于测试，不能复制到生产配置。

```bash
export PYTHONPATH="$PWD/src"
python3 -B -m ares_r.teaching.preview --examples
```

打开 [示教页面](http://127.0.0.1:8791/tools)。命令会输出三条带会话编号的链接，可分别查看 V 放置、V 双臂取料、W 放置的合成复验。

| 流程 | 模板 | 记录重点 |
|---|---|---|
| RU0F0 | ID12 | 单块、斜取方向、抬升 5 mm、收臂姿态 |
| RU0F0-02 | ID14 | 同一帧的预期数量、目标选择、抬升 15 mm |
| RV0P0 | ID16 | 送入、松开、旋转、推入与退出 |
| RV0F0 | ID18 | 双臂抓取点、同步过程与双侧结果 |
| RW0P0 | ID17 | 半块顺序、刷子、胸前交接与双臂退出 |

上述编号是示教流程标识。可用的 ROS 动作由运行系统的实时目录决定。示教确认和模拟结果不能当作实机完成回执。

## 偏置与公共组件

- 六泊位偏置快照按完整性和参考系校验，保存草稿和应用版本分开处理。
- D1 为左列料盘，D2 为右列筛网。D2 独立保存取料 ID11 和放料 ID2 的偏置选择，配置记录 `execution_bound=false`，未据此开通实机。
- 操作页组件涉及常用点、手动位姿、夹爪、软件移动锁和双臂操作。需配套后端，不能单独用页面控制设备。现场参数与设备服务未随本目录发布。
- `src/ares_r/reachability` 提供离线分析算法和可视化源码。计算依赖配套的 `model.json` 和 `dryer.json`。授权现场开发者可从同期私有归档的 `local` 目录启动完整工具。公开包不含真实标定或历史点位。

## 离线回归

在本目录使用以下命令。夹爪配置由测试替身提供，示教测试用合成基座和独立的阶段表。运行测试无需 ROS Master 或现场设备。

```bash
export PYTHONPATH="$PWD/src"
python3 -B -m unittest discover -s tests
python3 -B -m unittest discover -s ros1/tests
shasum -a 256 -c SHA256SUMS
```

本次通过 59 项通用及示教测试和 6 项夹爪测试。另对 V/W 的 6、4、11 个阶段分别完成合成演练。测试范围不含真实运动及跨机联调。
