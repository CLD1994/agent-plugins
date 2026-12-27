# 一次写入两页插件字段

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 通过受限接口一次修改两页的插件自有字段。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design/data-operations.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/pages/format.md
  - plugins/draft/docs/spec/pages/hierarchy.md
  - plugins/draft/docs/spec/pages/restructure.md
  - plugins/draft/docs/spec/links/references.md
  - plugins/draft/docs/spec/links/rewrite.md
  - plugins/draft/docs/spec/pages/status.md
  - plugins/draft/docs/spec/pages/relations.md
  - plugins/draft/docs/spec/pages/move.md
  - plugins/draft/docs/spec/operations/execution.md
  - plugins/draft/docs/spec/operations/recovery.md
  - plugins/draft/docs/spec/operations/results.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

使用[任务 01](01-installed-counter.md)的签名包、授权和真实 CLI，先按[前置 A](../prerequisites.md#a-统一隔离-wiki-的页头读写)把隔离 YAML 的核心读写与恢复验收完整。开发进度和已通过的用例由负责实施的分支记录。

## 实施顺序

1. **字段与来源。** 页头预留 `plugins`，先以完整插件 ID 区分所有者，再按该插件的字段名称定位记录。单个字段使用 JSON 兼容值；独立的 `{"$page": "pages/a.md"}` 是页面引用，普通同值字符串不是引用。引用的目标使用一行规范双引号标量。隔离 YAML 样本要验证字段从原文认证，移页、升降格和回收后的恢复随结构映射更新该标量；普通同名备注和其他字段应保留。
2. **两页写入与授权。** 从实际授权的读取记录提取字段依据。只读了页头时，提交用写锁内当前正文，不覆盖人的无关正文改动；完整页面读取仍绑定整页。任一页超出本次授权，或字段归属、目标页面或读取依据变化时，整批在写入第一页前拒绝。页面提交与恢复使用同一笔核心事务；插件调用状态和批次回执单独保存，按同一操作 ID 关联，不另写一次页面。
3. **标记随结构操作移动。** 复用当前结构计划的映射，只改经过认证的引用目标位置。插件停用也要改标记过的引用，普通文字与其他字段保留。先隔离验收，最终按字段操作所需页面协议接入。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/metadata.py`：插件字段归属、授权和输入核对。新页头接入确定后，沿实际页面读取、`page_metadata.py`、结构 mapping 与链接闭包消费者接入通用字段和引用。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py`；给现有 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py` 增加隔离回归样本。
- 已有边界测试位于 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_boundary.py`；与通知测试共用 `plugin_support.py` 中的真实签名 Wasm 通知记录器。

## 接口与调用约定

接口以[目标规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/pages/plugin-fields.md)和[Wasm 调用约定](../../../plugins/draft/docs/proposals/plugin-host-interface/design/interfaces/wasm-abi.md)为依据。复跑既有隔离候选时，可查[该版本的实验调用说明](https://github.com/CLD1994/agent-plugins/blob/441e4cba99a5a60c995878c10182060c626619f1/plugins/draft/docs/proposals/plugin-host-interface/specs/experimental-yaml.md)。请求只携带目标及候选字段；读取凭据和插件身份由宿主保存。整批只产生一项效果。

### 批量写入的执行路径

- `plugin_host/metadata.py` 解析整批请求；`host.py` 使用命令开始时的 Wiki 限额，在登记批次与首次写入前拒绝超限。新增本机 Wiki 批次配置读写，缺省 16 页，范围为 1–128 页；独立的 Wasm、输入字节与执行时限继续生效。维护者通过 `draft plugin metadata-limit --pages N --experimental --root WIKI` 保存本机上限，省略 `--pages` 则只读当前生效值。插件没有修改入口。超限诊断分别给出请求页数和有效上限，配置损坏不得回退到更宽权限或启动 Wasm。
- `metadata_records.py` 绑定 Wiki、插件、调用和整批操作 ID。执行器核对来源与各页归属后，先保存可进入核心写入的记录，再向核心交付写入计划。只读 `receipt` 不执行插件或修改文件；`recover-metadata` 在原插件运行锁内查证原批次，先核对核心证据的身份、目标和协议，不执行新调用。匹配的核心操作已确认时，仅保存批次终态；未完成时沿原核心事务恢复，不能确定时保留未确认。
- `confirmed_changes.py` 收集核心变更，`plugin_host/service.py` 按获准订阅投递。变更依据保存原写入插件身份供即时及错过通知后的补办过滤；该操作不回送给原写入插件，不阻止其他主体之后触发通知。

## 接口冻结前需要补齐的合同

| 问题 | 需要确定或验证什么 |
| --- | --- |
| 批量限制 | 每次调用最多提交一批。页数上限按 Wiki 配置；实施时确定默认值和可配范围，并保留宿主的独立运行预算。 |
| 批量回执 | 以[中断状态表](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/receipts.md#批量字段更新回执)为准。 |
| 跨 Wiki 并发 | 在 A 暂停页面提交时，B 必须能用同一安装包完成独立插件写入并取得匹配回执。检查 B 的核心写入，不用更长的数据库等待时间掩盖共享锁。 |

## 步骤与验收

- [ ] 用 `test_plugin_metadata_concurrency.py` 验证登记前后、第一份落盘后、整批确认后但调用回执丢失四处断点。原进程仍能写时，恢复须报告忙；只有确证未写才返回 `not_written`。用 `test_plugin_metadata_wasm.py` 核对匹配日志的继续写入、已完成、无变化、回滚及缺证据；对错操作 ID 和不同 Wiki 一律不写。查回执零写，重复恢复不运行插件或重写页面，调用状态和批次结果独立查询。
- [ ] 在 `test_plugin_metadata_concurrency.py` 把 A 暂停在两页中间。B 用同一已安装包先完成普通核心写入，再完成独立插件批次并回查；确认 A 仍未放行。不靠提高数据库等待时间通过。

- [ ] 两个 Wiki 配置不同页数上限，提交同一份介于两者之间的批次：较低上限的库应返回请求页数与有效上限且零写，较高上限的库在权限、来源和运行预算均满足时应一次确认整批。验证省略配置时采用默认值，插件不能修改上限。

- [ ] 同一个签名插件先提交一次包含两页的批次，再提交第二批。核对首批仍只有一个可查的结果，第二批未写入，回执不把首批误报为未发生。

- [ ] 从安装包运行一个订阅页面通知且获准写两页的签名插件。确认回调能写两页；写入确认后，另一获准订阅者收到变更，写入方不因本次写入再次启动，Agent 后续的独立写入仍可触发它。另验单页写权缺失时整笔拒绝，以及确认后投递前中断、按现状补办时不把该笔写入回送给发起插件。

- [ ] 先验证 A→B 和 B→A 作为一笔操作；其他插件字段、核心字段和原始正文保持不变。目标碰撞、当前命令启动时权限不足或任何依赖无法核实，整批在写入前拒绝；正在运行的命令不热加载授权改动。
- [ ] 并发对照：仅改无关正文且证据可核实时保留新正文；改关系输入或无法证明无关时不写两页。模拟第一份写后中断，确认无成功通知，从已有恢复边界收尾，重复恢复不重复写入。
- [ ] 验证已标记路径随移动一起更新，备注里的同名路径保持不变；把插件停用后重复用例。用统一 YAML 页头的隔离样本验证。
- [ ] 接入当前可恢复写入能力，再运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py -q` 与 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py -q`。若通用多页提交无法满足无部分成功，停止该切片并提出缺口，不能改用两次裸写。提交。
