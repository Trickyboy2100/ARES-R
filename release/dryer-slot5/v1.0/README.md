# AB2F5 / AB2P5 V1.0

2026-12-01：烘干机下层中间5号泊位，取、放功能实现 V1.0。

## 获取

公共源码分支 `codex/dryer-slot5-v1.0-20261201`，本目录 `site/` 为现场运行树的独立快照；没有覆盖仓库主程序或现场程序。

完整依赖和原始记录在私有仓库 [ARES-R-runtime-private](https://github.com/Trickyboy2100/ARES-R-runtime-private/tree/main/dryer-slot5/v1.0)，需要该仓库访问权限。下载其中的 `ares-dryer-slot5-v1-20261201.tar.gz`，SHA256见 `VERSION.json`。解压后的 `manifest.json` 包含841个文件的哈希。

## 使用

在已配置的现场根目录 `/home/yikun/ARES-R-RC1-20261019`：

```bash
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/AB2F5.py --execute
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/AB2P5.py --execute
PYTHONPATH=src .venv/bin/python experiments/dryer-slot-probe-20261201/cycle5.py --cycles 3 --execute
```

循环初态：5号位有料、右臂空手；执行前保持现场监督和急停可用。循环按取→放调用已有入口，成功才继续；失败或停止后不自动续跑。无 `--execute` 的循环仅显示顺序；单次取/放无该参数仍会扫描。

## 固定流程

- AB2F5：从当前位姿新鲜ID3 → 张开40% → MoveL 80mm/s到后退55mm预抓取 → MoveL 20mm/s前伸 → 闭爪稳定回读 → ServoJ抬升70mm并后撤100mm → MoveL 80mm/s到 `right/low_center`，持物结束。
- AB2P5：MoveL 80mm/s到 `right/low_center` → 新鲜ID3 → MoveL 80mm/s到泊位上方70mm → MoveL 20mm/s下降 → 松爪40% → MoveL 20mm/s后撤55mm → MoveL 80mm/s到 `right/low_center`。

两者复用 `dryer_actions.py`；偏置同源于 `site/worklog/runtime/operations/state.json → dryer.slots.lower_middle`，高度同源于 `slot_parameters.json`。本版不改运动逻辑、速度、偏置和现场程序。

## 验证事实

实机记录 `1796127175508296701-e4f8a3cf`：第一轮取67.55秒、放77.75秒，均退出0，共145.30秒。第二轮取料被操作员停止，不能标成三轮通过。

成功记录对应公共实现重构前入口，已另存完整原件。现行共用实现已通过十二分支模拟回归、传参/失败停止/日志回归和冻结后端加载测试；本次归档未执行实机运动。V1.0标记功能实现，不扩大为六泊位验收或ROS交付。

## 依赖与恢复

详见 [DEPENDENCIES.md](DEPENDENCIES.md)。SDK、二进制、模型、原始记录位于私有包，公共目录保存源码、参数、标定、版本、哈希和构建说明。不要仅复制两个入口。

`SHA256SUMS`覆盖本目录文件（不含哈希表自身），可在本目录执行 `shasum -a 256 -c SHA256SUMS`。
