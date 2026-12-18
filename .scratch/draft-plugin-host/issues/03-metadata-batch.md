# 一次写入两页插件字段

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 通过受限接口一次修改两页的插件自有字段。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/draft/pages-and-navigation.md
  - plugins/draft/docs/spec/draft/status-and-relations.md
  - plugins/draft/docs/spec/draft/structure.md
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/authority-and-projections.md
  - plugins/draft/docs/spec/runtime/recovery.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

使用[任务 01](01-installed-counter.md)的签名包、授权和真实 CLI，先按[前置 A](../prerequisites.md#a-统一隔离-wiki-的页头读写)把隔离 YAML 的核心读写与恢复验收完整。开发进度和已通过的用例见[开发分支的实施进度与验收](https://github.com/CLD1994/agent-plugins/blob/dot/draft-plugin-host-dev/.scratch/draft-plugin-host/progress.md)。

## 实施顺序

1. **字段与来源。** 页头预留 `plugins`，先以完整插件 ID 区分所有者，再按该插件的字段名称定位记录。单个字段使用 JSON 兼容值；独立的 `{"$page": "pages/a.md"}` 是页面引用，普通同值字符串不是引用。引用的目标使用一行规范双引号标量。隔离 YAML 样本要验证字段从原文认证，移页、升降格和回收后的恢复随结构映射更新该标量；普通同名备注和其他字段应保留。
2. **两页写入与授权。** 从实际授权的读取记录提取字段依据。只读了页头时，提交用写锁内当前正文，不覆盖人的无关正文改动；完整页面读取仍绑定整页。权限、字段归属、目标页面或读取依据变化时，两页均在第一份写入前拒绝。批量效果使用既有事务、恢复和回执，不添加第二套提交。
3. **标记随结构操作移动。** 复用当前结构计划的映射，只改经过认证的引用目标位置。插件停用也要改标记过的引用，普通文字与其他字段保留。先隔离验收，最后再替 YAML Wiki 开启对应的插件入口。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/metadata.py`：插件字段归属、授权和输入核对。新页头接入确定后，沿实际页面读取、`page_metadata.py`、结构 mapping 与链接闭包消费者接入通用字段和引用。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py`；给现有 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py` 增加隔离回归样本。
- 已有边界测试位于 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_boundary.py`；与通知测试共用 `plugin_support.py` 中的真实签名 Wasm 通知记录器。

## 接口与调用约定

以[隔离 YAML Wiki 的插件实验接口](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/experimental-yaml.md)为当前调用依据。请求只携带目标及候选字段；读取凭据和插件身份由宿主保存。整批只产生一项效果。

## 接口冻结前需要补齐的合同

| 问题 | 需要确定或验证什么 |
| --- | --- |
| 批量限制 | 每次调用最多提交一批。页数上限按 Wiki 配置；实施时确定默认值和可配范围，并保留宿主的独立运行预算。 |
| 批量回执 | 以[中断状态表](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md#批量写入在中断后如何结案)为准。 |
| 跨 Wiki 并发 | A 库在核心提交期间持有本机登记写事务。暂停 A 的提交，在 B 库发起插件请求，并对照独立的普通核心写入；核实阻塞、拒绝与回执后再决定是否调整锁的范围。不得为提速放宽提交前授权复核。 |

## 步骤与验收

- [ ] 从同一安装包分别验登记前退出、意图登记后但核心日志建立前退出、第一页落盘后退出、整批确认后但调用回执丢失；另验回滚和证据缺失。查回执零写，显式恢复依据证据结案或继续原操作。重复恢复不重复写，原调用结果与批次结果可独立查询。

- [ ] 两个 Wiki 配置不同页数上限，提交同一份介于两者之间的批次：较低上限的库应返回请求页数与有效上限且零写，较高上限的库在权限、来源和运行预算均满足时应一次确认整批。验证省略配置时采用默认值，插件不能修改上限。

- [ ] 同一个签名插件先提交一次包含两页的批次，再提交第二批。核对首批仍只有一个可查的结果，第二批未写入，回执不把首批误报为未发生。

- [ ] 从安装包运行一个订阅页面通知且获准写两页的签名插件。确认回调能写两页；写入确认后，另一获准订阅者收到变更，写入方不因本次写入再次启动，Agent 后续的独立写入仍可触发它。另验单页写权缺失时整笔拒绝，以及确认后投递前中断、按现状补办时不把该笔写入回送给发起插件。

- [ ] 先验证 A→B 和 B→A 作为一笔操作；其他插件字段、核心字段和原始正文保持不变。目标碰撞、权限被撤销或任何依赖无法核实，整笔写前拒绝。
- [ ] 并发对照：仅改无关正文且证据可核实时保留新正文；改关系输入或无法证明无关时不写两页。模拟第一份写后中断，确认无成功通知，从已有恢复边界收尾，重复恢复不重复写入。
- [ ] 验证已标记路径随移动一起更新，备注里的同名路径保持不变；把插件停用后重复用例。用统一 YAML 页头的隔离样本验证。
- [ ] 接入当前可恢复写入能力，再运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py -q` 与 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py -q`。若通用多页提交无法满足无部分成功，停止该切片并提出缺口，不能改用两次裸写。提交。
