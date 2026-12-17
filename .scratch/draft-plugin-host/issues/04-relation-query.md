# 按能力查询关系并生成汇总

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 提供受控关系能力查询与可验证的可选增强。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: needs-triage
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/runtime/interface.md
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [验证六类变更通知与插件启停](02-lifecycle-notices.md)：等待其公开入口与整条验收条件通过。
- [一次写入两页插件字段](03-metadata-batch.md)：等待其公开入口与整条验收条件通过。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/capabilities.py`：按公开能力与版本发现、转交和保留查询证据；修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/dispatch.py`：在同一次写入内归集核心事件与已核实的关系事件。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_relation_summary.py`、`plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/relations/` 与 `plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/summary/`：可独立构建的参考提供方和调用方。

## 接口与调用约定

`discover_capability(ctx: InvocationContext, request: CapabilityRequest) -> CapabilityResolution` 不执行插件；`query_capability(ctx: InvocationContext, request: CapabilityRequest) -> CapabilityResult` 仅按获准的范围运行选定提供方。请求含能力名、接口主版本、查询范围；结果带可核查来源，并区分不存在、歧义、不可用、成功空结果、成功有结果。已有的 `InvocationContext` 记录是否在提供方执行中，阻止继续下一跳。

## 步骤与验收

- [ ] 两个提供方能提供同一版本而未选定时返回歧义；已选提供方更换不改调用方代码。验证越权范围和被停用的提供方不能返回数据；提供方仍可读获准页头，但嵌套插件查询拒绝，不启动第三个插件。
- [ ] 固定样本 A 已确认、B 质疑 A：核实有质疑、核实为空、没有关系能力、能力故障分别验。无关系能力时基础版可用；已启用却查不成不冒充无质疑。页头字节未变但权限、提供方或证据失效，不返回旧增强汇总作为最新。
- [ ] 验证核心通知驱动关系插件、关系插件发布已核实的事件，汇总只接一次归集投递；收到一次事件后再用查询拿最新来源。限时未完成，保住正文并下次按现状补办。显式读取核实当前结果时不重写；必须刷新则写回确认后才返回，失败不返回正文。
- [ ] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_relation_summary.py -q`；把无提供方和有提供方的实现分别以公开入口在隔离 Wiki 验收，提交。
