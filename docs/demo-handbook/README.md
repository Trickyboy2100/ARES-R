# ARES-R 功能手册

v0.6 · 文档更新 2026-12-10

现场当前 ROS1 RunBlock 交付为 [R12 · 16 项](16-ros-r12-delivery.md)。双臂转移前收臂、转移后恢复均已通过实机验收。原生验证、ROS 接入和现场部署按版本记录。

本手册记录业务编号、工位、取放流程和验收证据。日常使用从 `docs/CHEATSHEET_OFFLINE.md` 和网页 `/demo-console` 开始。

## 阅读顺序

1. [编号与工位](01-naming.md)
2. [取放与 Utility 总目录](02-catalog.md)
3. [抓取功能详解](03-fetch.md)
4. [放置功能详解](04-place.md)
5. [Utility 与测试分支](05-utility.md)
6. [跨工位交接与完整任务](06-handover.md)
7. [原生到 ROS 的交付流程](07-delivery.md)
8. [证据、参数与旧名称索引](08-evidence.md)
9. [维护与下一步](09-maintenance.md)
10. [版本、目录与安全更新](10-repository-guide.md)
11. [近期进展与待办](11-current-status.md)
12. [ROS Feedback 接口与状态](12-ros-feedback.md)
13. [抗折抗压工位 U / V / W](13-concrete-uvw.md)
14. [天平料盘与筛网 · V3.0 候选](14-scale-v3.md)
15. [业务状态与 ROS 动作登记](15-business-action-registry.md)
16. [ROS1 R12 · 16 项功能块交付](16-ros-r12-delivery.md)

## 常用功能

- **除尘收料专机**：D1 是左列料盘的导航站，D2 是右列筛网的导航站。R11 历史动作编号另见 [编号与工位](01-naming.md)。

- **AA0F0 / RA0F0**：料盘天平取料并持稳。V2.0配置复制自新TCP 3下完成的零偏置V1.4；正式别名独立实机及ROS端到端验收待核实。本手册不将复制视为一次新验收。[抓取流程](03-fetch.md)
- **AA0P0 / RA0P0**：料盘放回天平。原生默认 V1.2 已完成放置、释放、退出与回 center。V1.3 提速候选和 ROS 独立放置待验收。[放置流程](04-place.md)
- **AC0F0-02**：筛网原位抓放开发分支。历史 ID6 与 ID10/TCP 3 分别记录，实际启动资格由当前后端预检给出。[抓取流程](03-fetch.md)
- **ROS Demo01**：扫描、回 center、再回已保存右前高位，继续使用已交付的 ROS Action。[Utility](05-utility.md)
- **AB2P5 / RB2P5**：烘干箱下中料盘放置有 11 月 11 日原生完整记录。六泊位的取、放共十二项，按工位和参数逐项记录证据。[全部功能](02-catalog.md)

## 状态含义

| 维度 | 记录内容 |
|---|---|
| 原生实机 | 完整成功、阶段成功、历史成功、仅规划、待验证 |
| 参数绑定 | 当次参数快照及哈希，或当前参数已读但当次哈希缺失 |
| ROS | 未适配、适配/回放、实机调用通过、已交付 |
| 最近运行 | 最近一次成功或故障，独立于历史成功记录 |

Golden 表示明确版本及范围的实机验证结果。ROS 表示通信入口类型。Delivered 表示实际完成交付。Utility 表示功能类别。

## 网页与源码

网页入口为 `/demo-handbook`，左侧目录、页内检索、上一页/下一页和打印可用。源码在 `docs/demo-handbook/`，`catalog.json` 保存目录映射。运行 `python3 scripts/build_demo_handbook.py` 生成 `src/ares_r/webui/demo_handbook.html`。网页为静态阅读页面。

新实机结果按对应功能、版本和调用方式登记。运行入口、持物状态和最新任务结果以当前后端回读为准。
