# Draft 当前规格

本页是 Draft 现行行为规格的入口。各规格定义使用者及集成程序可以依赖的行为。拟新增或调整的行为见对应[提案](../proposals/index.md)。

## 普通 Markdown Wiki

- [正文读取与搜索](wiki/note-access.md)
- [链接检查与导航查询](wiki/links.md)
- [创建、更新与追加](wiki/writes.md)
- [单篇移页与恢复](wiki/move.md)

## 受管理的 Markdown Wiki

- [根的创建、登记与生命周期](draft/lifecycle.md)
- [页面与导航](draft/pages-and-navigation.md)
- [状态与关系](draft/status-and-relations.md)
- [资源与链接](draft/resources-and-links.md)
- [页面编辑](draft/page-edits.md)
- [结构操作](draft/structure.md)
- [回收与恢复](draft/trash-and-restore.md)
- [查询与检查](draft/query-check-and-output.md)
- [结论快照](draft/conclusions.md)

## 对外接口与运行时

- [交付身份与入口](delivery/plugin-and-entrypoints.md)
- [运行时接口](runtime/interface.md)
- [初始化与平台支持](runtime/initialization-and-platform.md)
- [准入与副作用](runtime/admission-and-effects.md)
- [持久提交与派生资料](runtime/authority-and-projections.md)
- [生命周期与外部交接](runtime/lifecycle-and-handoff.md)
- [显式恢复](runtime/recovery.md)
- [结果、错误与可观测性](runtime/errors-and-observability.md)

## 其他文档

- [架构决策](../adr/index.md)解释设计取舍。
- 在独立 Draft 工作区试用文档时，按[迁移参考](../../skills/draft/references/migration.md#迁移参考)构建候选根并检查复制后的链接；仓库中的原规格仍由上述入口维护。
