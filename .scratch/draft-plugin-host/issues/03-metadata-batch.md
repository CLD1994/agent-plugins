# 一次写入两页插件字段

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 通过受限接口一次修改两页的插件自有字段。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: needs-triage
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/authority-and-projections.md
  - plugins/draft/docs/spec/runtime/recovery.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [从安装包运行首个第三方计数器](01-installed-counter.md)：等待其公开入口与整条验收条件通过。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/metadata.py`：插件字段归属、授权和输入核对。修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/page_metadata.py` 与 `plugins/draft/skills/draft/scripts/runtime/src/draft/move_closure.py` 的通用页头与已标记引用接头；保持现有 `plugins/draft/skills/draft/scripts/runtime/src/draft/frontmatter.py` 的旧格式行为。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py`；给现有 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py` 增加隔离回归样本。

## 接口与调用约定

`update_metadata(ctx: InvocationContext, edits: tuple[MetadataEdit, ...]) -> WriteOutcome`。单个 `MetadataEdit` 有页面标识、自有字段、候选值及宿主可核实的依赖凭据。插件不能以自报的依赖替代宿主读取证据；整笔结果使用已有写入结果的确认、拒绝、未确认语义，不为每页制造一个成功。

## 步骤与验收

- [ ] 先验证 A→B 和 B→A 作为一笔操作；其他插件字段、核心字段和原始正文保持不变。目标碰撞、权限被撤销或任何依赖无法核实，整笔写前拒绝。
- [ ] 并发对照：仅改无关正文且证据可核实时保留新正文；改关系输入或无法证明无关时不写两页。模拟第一份写后中断，确认无成功通知，从已有恢复边界收尾，重复恢复不重复写入。
- [ ] 验证已标记路径随移动一起更新，备注里的同名路径保持不变；把插件停用后重复用例。只在新格式样本试验；不创建生产迁移入口。
- [ ] 接入当前可恢复写入能力，再运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py -q` 与 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py -q`。若通用多页提交无法满足无部分成功，停止该切片并提出缺口，不能改用两次裸写。提交。
