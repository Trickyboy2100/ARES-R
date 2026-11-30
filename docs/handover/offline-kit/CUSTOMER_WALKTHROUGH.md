# 离线操作教程

本教程从已有登记功能创建两个独立草稿：一个称上筛网取料功能，一个称上筛网放料功能。两者用于说明配置、来源、持物交接与失败语义；不调用机器人。

以下命令从仓库根目录运行，输出放在 `/tmp/ares-offline-kit-example/`。已有现场参数只读。输出目录可替换为其他独立目录。

## 1. 查询当前实际能力

```bash
mkdir -p /tmp/ares-offline-kit-example
python3 tools/function_authoring/cli.py --repo . catalog
python3 tools/function_authoring/cli.py --repo . audit \
  --output /tmp/ares-offline-kit-example/source-audit.json
```

查询结果应区分登记存在、参数已绑定、历史验收记录与当前发布状态。不能仅根据功能名称判断是否可执行。`NOT_BOUND`、缺失来源或哈希不一致均是需要补齐的资料，不应使用相邻功能的参数替代。

本教程采用的登记ID：

| 类型 | ID | 用途 |
| --- | --- | --- |
| 取料 | `pick.scale.sieve.v1` | 已有筛网抓取流程的离线起点 |
| 放料 | `place.scale.sieve.v1` | 已有称上筛网放置资料的离线起点 |

若当前检出分支缺少对应来源，查询或复制应报告缺失。应先补齐同版本资料，不能把本教程文字当作来源文件。

## 2. 创建两个独立草稿

```bash
python3 tools/function_authoring/cli.py --repo . clone pick.scale.sieve.v1 \
  --id sample.scale.sieve.pick --version 0.1.0 \
  --output /tmp/ares-offline-kit-example/pick.json

python3 tools/function_authoring/cli.py --repo . clone place.scale.sieve.v1 \
  --id sample.scale.sieve.place --version 0.1.0 \
  --output /tmp/ares-offline-kit-example/place.json
```

新ID只标识离线草稿，不向现场功能注册表写入新入口。源功能与原参数保持不变。复制后应保留源ID、源版本与SHA；名称修改不等于完成了新的对象适配。

首轮操作只改变草稿的标识和版本，再验证可重复性。需要改变对象尺寸、抓取位置、接近距离或末状态时，应先检查草稿实际开放的字段及其来源；本版没有自动完成新对象标定的向导，不应向JSON中随意追加字段并期待现场程序读取。

## 3. 验证并解释有效输入

```bash
python3 tools/function_authoring/cli.py --repo . validate \
  /tmp/ares-offline-kit-example/pick.json
python3 tools/function_authoring/cli.py --repo . explain \
  /tmp/ares-offline-kit-example/pick.json

python3 tools/function_authoring/cli.py --repo . validate \
  /tmp/ares-offline-kit-example/place.json
python3 tools/function_authoring/cli.py --repo . explain \
  /tmp/ares-offline-kit-example/place.json
```

检查重点是有效参数从哪里来、继承了哪个已有执行器合同、哪些数据需要现场确认。不能仅检查“返回成功”。例如，历史筛网取料链包含230mm抬升，这不是所有新对象默认都适用的动作。

本阶段不会重新扫描、计算IK或运行cuRobo。若需要比较真实规划效果，应另行组织冻结场景与GPU回放；其证据不由普通配置验证产生。

### 修改一个参数，不修改Python

打开生成的 `place.json`，保留整个 `template` 字段，将版本改为 `0.1.1`，把原空 `overrides` 改为：

```json
{
  "stages.dmp_place.descent_m": 0.09
}
```

这是**仅用于离线练习**的90mm下降参数，不是推荐现场值。重新运行 `validate` 和 `explain`，应能看到该字段来源变为override，而源参数SHA保持不变。生成数据包时使用新版本名，例如 `place-0.1.1.zip`。

可改字段以 `catalog` 列出的该模板实际字段为准。当前只开放有限数值/向量项；未知字段、执行开关、路径或任意Python代码不能通过配置注入。数值落在作者工具允许范围内，不代表已经完成实机几何验证。不要修改草稿中的来源哈希、`OFFLINE_DRAFT`或`execution_enabled=false`来伪装发布状态。

## 4. 先弄清检测位姿，再讨论偏置

检测服务返回六个数，并不足以说明它们代表哪个物理点。必须同时知道单位、姿态约定、来源坐标系和以下语义之一：

| 检测语义 | 返回值表示 | 正确后续处理 |
| --- | --- | --- |
| `TCP_TARGET` | 检测项目已经给出工具应到达的位姿 | 只完成已声明的坐标转换和明确的任务补偿；不能再追加一遍物体→TCP抓取偏置 |
| `OBJECT_REFERENCE` | 被抓取对象的已定义参考系 | 结合有来源的对象→TCP抓取关系计算工具目标 |
| `FIXTURE_REFERENCE` | 工装角点或其他定位参考系 | 参考点→槽位→取/放TCP，逐项组合 |

约定 `T_A_B` 表示把B系坐标转换到A系。工装槽位的目标链为：

```text
T_BODY_TCP = T_BODY_REFERENCE × T_REFERENCE_SLOT × T_SLOT_TCP
```

这里的“参考点”“槽位”“TCP”不是同一个原点。相同的角点检测可以给六个槽位提供定位，但取和放的TCP接触关系仍需分别配置。

放置时不能只知道槽位而忽略实际抓法。教学计算将最后一项展开为：

```text
T_SLOT_TCP = T_SLOT_OBJECT_desired × inverse(T_TCP_OBJECT_held)
T_BODY_TCP = T_BODY_FIXTURE × T_FIXTURE_SLOT
             × T_SLOT_OBJECT_desired × inverse(T_TCP_OBJECT_held)
```

`T_SLOT_OBJECT_desired`表示物体正确放入槽位后的关系，`T_TCP_OBJECT_held`表示当前实际夹持关系。改变抓法会改变后者，从而改变TCP放置目标；工装角点坐标不变也不能直接复用旧目标。

运行坐标教学样例：

```bash
python3 tools/function_authoring/cli.py --repo . pose-preview \
  tools/function_authoring/examples/tcp_target.json \
  --output /tmp/ares-offline-kit-example/tcp-preview.json
```

该样例是合成数据，不是任何现场可执行目标。输出用于核对矩阵链、BODY与局部偏置的区别，以及是否发生重复补偿。即使结果落在看似合理的范围，也不能把它直接交给现场执行器。

另外两个成功样例及一个错误样例：

```bash
python3 tools/function_authoring/cli.py --repo . pose-preview \
  tools/function_authoring/examples/object_reference.json
python3 tools/function_authoring/cli.py --repo . pose-preview \
  tools/function_authoring/examples/fixture_reference.json
python3 tools/function_authoring/cli.py --repo . pose-preview \
  tools/function_authoring/examples/wrong_double_compensation.json
```

最后一条预期拒绝重复补偿，不能为了让教学示例全部显示成功而改成可接受输入。成功输出的 `raw_body_pose`、`goal_body_pose`、`transform_chain`、`translation_m`及`matrix4x4`用于解释计算；`OFFLINE_MATH_ONLY`标识其范围。

新工位必须回答：参考点在哪里、轴朝哪里、检测返回的是参考点还是最终TCP、偏置沿哪个坐标系、旋转是局部增量还是绝对姿态。答案应来自相机项目设置、示教或测量记录，不能靠字段名称猜测。

## 5. 六泊位配置如何复用

现有六槽解析器读取：

- `worklog/runtime/operations/state.json`：WebUI保存的 `dryer.slots` 及参考点观测。
- `config/ros_dryer_tasks.json`：各槽位的取/放TCP偏置和接触动作参数。

规范存储的槽位偏置为 `DETECTION`。BODY显示值转换后才可存回，不能将BODY数值当作DETECTION数值再次旋转。解析结果绑定观测epoch、底盘版本、参数版本与SHA，WebUI更改后旧结果应失效。

本离线包不会读取现场动态文件或修改槽位占用。使用六槽样例前，需提供来源明确的文件副本；缺失值保持未配置。现有六槽目标解析通过，也不代表六取六放已完成实机执行适配。

## 6. 构建与核验数据包

```bash
python3 tools/function_authoring/cli.py --repo . build \
  /tmp/ares-offline-kit-example/pick.json \
  --output /tmp/ares-offline-kit-example/pick-0.1.0.zip

python3 tools/function_authoring/cli.py --repo . verify \
  /tmp/ares-offline-kit-example/pick-0.1.0.zip
```

放料草稿采用相同步骤。构建只导出允许的数据内容、有效参数、来源和哈希，不把完整现场目录打包。核验既检查包内完整性，也结合 `--repo` 检查来源依赖；缺少对应源码版本时不能宣称来源已核验。

包必须可重复生成和核验。任何修改均需重新构建，不能修改ZIP内部文件后仍沿用旧清单。构建产物不是运动轨迹包，也不是ROS服务的运行授权。

当前包固定包含 `draft.json`、`effective.json`、`contract.json`、`manifest.json`和`SHA256SUMS`。`effective.json`是允许字段的参数投影，不是可直接安装的完整运行配置。SHA与来源核验不代替数字签名或实机验收。

## 7. 运行无硬件回放

```bash
python3 tools/function_authoring/cli.py --repo . replay
```

回放报告应逐项标明输入来源：真实历史归档、合成阶段事件或故障注入。合成事件用于验证软件状态处理，不能与相机点云回放、cuRobo轨迹求解或实机成功混为一谈。

重点核对以下结果：

1. 取料确认后产生持物会话；放料要求匹配的会话、工具与几何版本。
2. 释放未确认时，不能把任务结束为“已放好”。
3. 释放确认后退出失败，仍保留 `RELEASED_CONFIRMED`，不能回滚成持物状态。
4. 同一请求重复提交不产生另一项任务；请求内容变更不能复用旧request ID。
5. 停止未经确认或运行中重启时，保留不确定状态，不能假装任务从未执行。

## 完成标准

离线练习完成应留下两份草稿、解释结果、数据包、来源审计与回放报告；它们能够在另一份相同源码版本上重新核验。现场接入前继续按[现场验收清单](ONSITE_ACCEPTANCE.md)确认检测语义、接触几何、持物交接、真实完成回读和调用接口。
