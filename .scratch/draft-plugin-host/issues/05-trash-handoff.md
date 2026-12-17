# 单条系统回收与丢失回执查证

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 让隔离样本通过真实系统回收并可在丢失响应后查证。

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
  - plugins/draft/docs/spec/runtime/lifecycle-and-handoff.md
  - plugins/draft/docs/spec/runtime/recovery.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [验证六类变更通知与插件启停](02-lifecycle-notices.md)：等待其公开入口与整条验收条件通过。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/handoff.py` 与 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/handoff_worker.py`：授权、回执与单项辅助进程分离。复用 `plugins/draft/skills/draft/scripts/runtime/src/draft/trash_lifecycle.py`、`plugins/draft/skills/draft/scripts/runtime/src/draft/trash_package.py` 已有状态和包证据，不能同时走旧内置路径和插件路径。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_handoff.py` 和 `plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/trash/`。

## 接口与调用约定

`request_handoff(ctx: InvocationContext, item: TrashItemRef) -> EffectOutcome` 一次只接受受授权的回收项引用；`inspect_effect(wiki: Path, key: EffectLookup) -> EffectOutcome` 是 Agent 只读入口，不启动插件、辅助进程或恢复。交接尝试必须在允许辅助进程发送之前留下可恢复记录；请求方不必先收到最终回复才具备查找依据。

## 步骤与验收

- [ ] 用临时条目确认真实适配器成功交接；无授权、任意路径及平台无法确认能力一律不发起。普通页面移入 Draft 自管回收站仍不需要插件。
- [ ] 注入「可交接记录前」「可能交接后」「结果落盘后」三个断点。分别核对未发生、未确认、已确认；重启后只读查证不重发。不要用终止辅助进程的结果替代外部回执。
- [ ] 在隔离库验证已有内置交接与参考插件不同时处理同一条记录；对可能重叠的路由不能证明互斥时不启用参考链路。保持现行到期、恢复与清理规则不变。
- [ ] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_handoff.py -q`。替身用于控制故障时点；记录实际成功交接的系统、适配器和独立读回。真实用户文件不参与；提交。
