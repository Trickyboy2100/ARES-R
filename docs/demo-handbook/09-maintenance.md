# 更新机制与下一步

## 文件结构

- `README.md` 入口、状态概述。
- `01-naming.md` 编号与工位约定。
- `catalog.json` 文档目录事实与别名映射。
- `02-catalog.md` 由目录生成的取放/Utility总表。
- `03-fetch.md` 抓取过程与参数。
- `04-place.md` 放置过程与参数。
- `05-utility.md` 通用功能、测试分支、历史Scheme。
- `06-handover.md` 持物高度、转场及跨工位合同。
- `07-delivery.md` 原生到ROS适配与交付。
- `08-evidence.md` 当前参数版本和证据索引。
- `scripts/build_demo_handbook.py` 构建及一致性检查。

## 更新时机

每次完整实机成功、有效参数变更、ROS完整联调或交付包生成后，更新对应条目。未完成实验只更新last_attempt，保留last_full_physical_success。重要阶段结束形成版本与Git提交。

维护者读取真实result/native/controller反馈后，更新catalog状态、参数SHA、证据路径与相应流程文档。构建器负责格式与链接一致性，实机结论由证据审阅产生。网页页头显示文档版本与证据日期，避免静态手册被理解为实时运行状态。

## 11月17日待办快照

以下保留原计划，不代表11月30日仍全部未完成。较新结论与未决事项见[近期进展与待办](11-current-status.md)。

1. D1 左列料盘位已登记在地图 383。继续登记 D2 右列筛网位，并按当前 SLAM 地图绑定其余待确认站位。
2. 校正Console筛网全链strategy分派，补充未知strategy拒绝测试。
3. 复用原生下中、专机、筛网天平放置成功记录，接通薄ROS调用。
4. 核对ID2料盘当前V7与11月9日成功运行参数；确认ID9称/程工位身份。
5. 提取独立HOLD出口，定义低层烘干箱entry profile。
6. 将剩余槽位偏置和动作方向写成配置，逐槽验收。
7. Console功能墙已显示新编号、文档链接、原生与ROS独立状态；待接入项保留卡片。维护显式launch_alias映射，独立Fetch出口接通后再更新入口。

## 维护命令

```sh
python3 scripts/build_demo_handbook.py
python3 scripts/build_demo_handbook.py --check
```

网页产物为单个HTML，支持离线打开和ARES网页路径 `/demo-handbook`。保存 Markdown 与JSON为Git源码，HTML为生成产物。只更新本手册文件时无需读取机器人控制接口。

## 变更记录

2026-11-17 v0.1 建立五位编号、A/R对应表、20项业务取放目录、Utility/测试分支映射、原生实机证据索引、交接高度设计和ROS交付流程。尚未将编号注册为运行alias，尚未据此更改任何物理任务参数。

2026-11-17 v0.2 Console默认使用功能墙，30项卡片按取/放/Utility/完整流程/测试分支分组；运行监控保留。目录构建增加 `python3 scripts/build_demo_wall.py`，详情见 `docs/integration/DEMO_CONSOLE_CAPABILITY_WALL.md`。

2026-11-30 v0.3 合入11月19–20日本地已保存的取放版本记录，区分来源版本验证、独立原生验收和ROS验收；增加版本/目录导航和待办页。本轮仅构建静态手册，不运行功能墙生成器、不修改发布状态或启动入口。部署使用备份、更新前哈希核对及HTML原子替换，无需重启服务。
