# 显式刷新结论并核实发布效果

> **给负责执行本计划的 Agent：** 逐项落实。用复选框跟踪验收。

**目标：** Agent 通过显式插件命令更新结论，使用独立文件读取和写入回执确认结果。

**架构：** 复用现有 `invoke` 和 `receipt`。宿主负责运行、来源核验和提交；Agent 负责用 shell 读本文档引用的输出路径。

**参考：** [插件规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugin-host.md#派生输出与冲突) · [汇总规格](../../../plugins/draft/docs/proposals/reactive-conclusions/specs/conclusions-refresh.md)

## 全局约束

沿用[实施计划](../map.md#全局约束)。保留旧实验回执及独立恢复。既有合格查询触发回收不变，预演、`draft check` 和 shell 直读不触发。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/design.md
  - plugins/draft/docs/proposals/reactive-conclusions/specs/conclusions-refresh.md
Parent: .scratch/draft-plugin-host/map.md

[查看安装包验收记录](../acceptance-contract-2026-12-19.md)。
- [x] **验收一次未查成的请求随后恢复。** 让允许基础输出的签名插件在提供方停用时生成基础汇总，核对它没有宣称没有关系。不碰任何 Markdown，只重新启用同一提供方；主动 `read-derived` 不得把旧内容当作最新，须重新查证并在确认发布后返回增强结果。继续不可用时不得将本次结果当成成功的关系核验；无提供方时基础汇总保持可用。用旧候选包和修订后安装包执行同一断言。
