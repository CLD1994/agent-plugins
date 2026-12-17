# 一次写入两页插件字段

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 通过受限接口一次修改两页的插件自有字段。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: needs-info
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

[任务 01](01-installed-counter.md) 已交付的安装包、真实 CLI、授权和 Wasm 执行足够支撑本任务的实验；不等待其余发布门禁或任务 02 的缓存清理。

当前缺少公开入口可消费的插件页头事实。需要核对[页面格式整合](../../draft-page-frontmatter/issues/01-yaml-page-io.md#格式整合与关闭)的接入安排，提供能在隔离根读写新页头、同时保留现有 Wiki 关系行为的候选。本项只阻塞插件字段更新和通用标记引用；已有多页写入、恢复和旧格式兼容边界可以独立验证，结果见下文。

## 当前接缝与后续实施条件

基线 `1612b194993653c09ba3c3b0bb00284810e7062d` 的实际调用链是
`cli → page_metadata → markdown.parse_page → OperationPlan → operations.execute_plan`。
`parse_page` 读取 H1 后的引用机器块；`frontmatter.parse_frontmatter` 是独立的 YAML
认证器，没有接入页面读取、图、Check 或写入路径。它只认证核心字段，没有插件命名空间
和通用路径引用事实。`frontmatter.py` 不是现用旧格式读写器。

| 已实测的输入或状态 | 当前结果与本任务所需能力 |
| --- | --- |
| `pages/a.md` 为 `---`、`status: pending`、`parent: index.md`、`---`，其后为 `# a` 和正文。 | 直接 YAML 认证成功；真实 CLI `check` 对该页报告 `page.missing_title`。只给宿主接上 YAML parser，核心提交后的 Check 仍不能确认这份页面。 |
| 在上述头部增加一个 `plugins` 映射。 | 独立 parser 返回 `page.frontmatter_invalid`，`reason=unknown_key`。这个例子只定位当前模型的缺口，不规定将来的字段名。 |
| 旧式 `relation add A challenges B`。 | 两端进入同一个持久操作；整组确认后才向真实 Wasm 投递一次合并通知。可以复用多页提交机制，不需要另造两次单页写入。 |
| 计划形成后 B 的正文或关系变化。 | 当前观察保存整页摘要，两页均在写前拒绝；尚无宿主认证的“只读页头、正文未参与计算”证据，不能放行正文变化。 |
| 首份页面落盘、应用标记尚未保存时退出进程。 | 恢复能识别这一份 after 和另一份 before，完成同一操作；重复恢复不重写页面。若第二页被外部改动，则拒绝并保留现场。 |

可行的后续安排是先取得完整的新页头读写接入候选，再在其认证结果上增加插件字段和
通用引用事实。格式整合计划要求所有仍可达的受管理读取器、模型、写入器和直接消费者
在同一候选切换，同一根不能按页面或命令采用不同协议；本任务同时要求现用 Wiki 的
旧关系继续可用。需要由该接入安排明确隔离新格式样本如何进入公开 CLI，不能仅在插件
命令中绕过 Check。具体字段编码和 ABI 可以继续保持实验；它们不构成等待公开冻结的理由。

### 需要确认的一个格式决定

是否允许新建隔离 Wiki 在初始化时显式绑定实验页头协议，并要求该根的所有可达命令统一
消费它？当前 [初始化接口](../../../plugins/draft/docs/spec/runtime/interface.md#公开入口与-root)
只有 `init ROOT [--candidate]` 和根状态选择，[登记合同](../../../plugins/draft/docs/spec/draft/lifecycle.md#根生命周期)
只推进根状态且不改页面字节；它们尚未定义协议选择。marker 的编码属于私有实现，并不
等于可以从中推导新的格式政策。

复现：在隔离目录用当前 CLI `init`、`create pages/a.md --title a --status pending`，
把该页替换为上表的合法 YAML 样本，再运行 `check`；直接头部认证成功，而公开检查报告
`page.missing_title`。建议沿现有 YAML 总任务形成统一读写候选，并明确旧根兼容与新根
进入方式后复用；宿主继续推进不依赖此决定的独立切片，不自行新增格式切换或命令回退。

接入安排明确后，继续下面两份业务切片，不另建一套恢复协议：

1. **两页字段批量更新。** 宿主的窄读取返回已认证的页头事实，并在本次调用内记录实际
   读到的字段、页面身份及查询成员；完整页面读取仍保留整页依赖。提交时在现有写锁内重新
   认证当前授权、两页身份和这些事实，全部通过后，使用当前页面正文构造同一个
   `OperationPlan`。目标重复、越权或任一相关事实变化必须在第一份页面写入前拒绝。
   单项批量效果须绑定同一个操作标识和全部目标，回执只在整组确认后完成；中断后的查证
   依据该操作记录，不按某一页已经可见推断成功。
2. **通用标记引用的结构改写。** 页面读取结果提供经认证的引用目标和原文位置；move 的
   同一结构 mapping 收集并改写这些位置，不查询插件安装或启用状态。与新路径页面、
   父导航和正文链接一起进入原有可恢复计划。用新格式两页样本验证停用前后和普通文本
   对照，并继续运行旧式关系兼容测试。字段归属与路径标记属于通用页头模型，不能由
   关系参考插件的名称决定。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/metadata.py`：插件字段归属、授权和输入核对。新页头接入确定后，沿实际页面读取、`page_metadata.py`、结构 mapping 与链接闭包消费者接入通用字段和引用；保留现用旧格式行为。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py`；给现有 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py` 增加隔离回归样本。
- 已有边界测试位于 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_boundary.py`；与通知测试共用 `plugin_support.py` 中的真实签名 Wasm 通知记录器。

## 接口与调用约定

`update_metadata(ctx: InvocationContext, edits: tuple[MetadataEdit, ...]) -> WriteOutcome`。单个 `MetadataEdit` 有页面标识、自有字段、候选值及宿主可核实的依赖凭据。插件不能以自报的依赖替代宿主读取证据；整笔结果使用已有写入结果的确认、拒绝、未确认语义，不为每页制造一个成功。

## 步骤与验收

- [x] 核对现用多页写入边界：真实旧关系 CLI 一笔修改两页、Wasm 合并通知、首份落盘后进程终止、显式恢复、重复恢复、外部变化保留现场，以及停用插件后的旧关系移页兼容。该项不代替以下插件字段验收。
- [ ] 先验证 A→B 和 B→A 作为一笔操作；其他插件字段、核心字段和原始正文保持不变。目标碰撞、权限被撤销或任何依赖无法核实，整笔写前拒绝。
- [ ] 并发对照：仅改无关正文且证据可核实时保留新正文；改关系输入或无法证明无关时不写两页。模拟第一份写后中断，确认无成功通知，从已有恢复边界收尾，重复恢复不重复写入。
- [ ] 验证已标记路径随移动一起更新，备注里的同名路径保持不变；把插件停用后重复用例。只在新格式样本试验；不创建生产迁移入口。
- [ ] 接入当前可恢复写入能力，再运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py -q` 与 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py -q`。若通用多页提交无法满足无部分成功，停止该切片并提出缺口，不能改用两次裸写。提交。

## Comments

2026-12-17（UTC）：从远端核验的 `1612b194993653c09ba3c3b0bb00284810e7062d` 开始，
按已授权实验范围核对现有多页边界。环境为独立 Cloud Linux x86_64、Python 3.12.14、
Wasmtime 51.0.0；样本全部通过真实 `init` 登记，机器安装与授权隔离在测试目录。

新增边界测试 6 项通过：两页核心字段和混合换行正文精确保留；成功后真实 Wasm 只收到
一次、同操作标识的四项通知；正文或关系依据变化时两页写前拒绝；首份页面写后真实进程
退出没有成功输出、通知或插件登记变化。新进程 `recover` 返回 `fixed_count=1` 和两页
路径，再次恢复为 `fixed_count=0`，页面字节、修改时间和恢复记录不变。中断后外部改动
第二页，`recover` 返回退出码 3 与 `operation.external_change`，保留较新正文和恢复证据。
停用通知插件后旧关系移页仍更新正式链接，普通文本中的原路径不变。

相关回归共 77 项通过，命令为在运行时项目目录执行
`uv run --locked pytest tests/integration/test_plugin_metadata_boundary.py tests/integration/test_plugin_notices.py tests/integration/test_move_promotion.py tests/integration/test_relation_repair.py tests/integration/test_frontmatter_diagnostics.py -q`。
三个改动的 Python 测试文件通过 Ruff、格式检查和 Pyright（0 errors / 0 warnings）。
没有修改生产代码；未重复运行全量核心、适配层、冷安装或其他平台测试。

任务保持 open：没有交付 Wasm 两页插件字段接口，也没有验证新标记引用、字段级授权、
无关正文合并或批量效果回执。这些都需要上述页头接入；本次没有扩大写入能力或改变现行
核心结果，旧关系测试不能作为这些能力已完成的证据。

2026-12-17（UTC，后续远端核对）：远端 `main` 为
`122ddb21aaf89d5de12e91e76eaaff579545244f`，YAML 总任务及相关页面、根生命周期和初始化
接口与本分支相同。`parse_frontmatter` 仍只被自身的重写函数调用，没有公开读取接入。
远端 `tests/draft-frontmatter-write-contract`（`d881236bcc683133a73d41211bfc973912f0484f`）
和 `test/draft-metadata-byte-contracts`（`d0dfc1d3f9a0c9193636c8aba16d51e07fc71aab`）
是测试改动，`dot/draft-sdd-layout`（`74f475ad83659093805f7939c3114ec9fb4895dd`）的
页面解析器亦未接入 YAML。远端没有计划所指的 YAML 归档引用；GitHub 当前开放 PR 列表
为空。没有核实到可直接采用的统一接入候选，未导入其他分支或另写 YAML 实现。
