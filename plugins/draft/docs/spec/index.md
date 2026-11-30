# Draft 当前规格

本页是 Draft 插件现行设计规格的唯一入口。正式规格页面只表达已确认且当前有效的行为；历史 provenance（来源记录）通过页面的 `来源` 区域按需读取。

## 治理

- [权威与成员资格](governance/authority.md)
- [迁移与原子切换](governance/migration.md)
- [变更规格与任务文档](governance/feature-specs.md)
- [行为合同登记](governance/contract-register.md)

## Draft 领域

- [生命周期](draft/lifecycle.md)
- [页面与导航](draft/pages-and-navigation.md)
- [状态与关系](draft/status-and-relations.md)
- [资源与链接](draft/resources-and-links.md)
- [页面编辑](draft/page-edits.md)
- [结构操作](draft/structure.md)
- [Trash 与 Restore](draft/trash-and-restore.md)
- [查询、检查与输出](draft/query-check-and-output.md)
- [结论快照](draft/conclusions.md)

## 交付与运行时

- [插件与入口](delivery/plugin-and-entrypoints.md)
- [运行时接口](runtime/interface.md)
- [初始化与平台](runtime/initialization-and-platform.md)
- [准入与副作用](runtime/admission-and-effects.md)
- [权威与投影](runtime/authority-and-projections.md)
- [生命周期与 handoff](runtime/lifecycle-and-handoff.md)
- [恢复](runtime/recovery.md)
- [错误与可观测性](runtime/errors-and-observability.md)

## 架构决策与文档试用

- [架构决策记录](../adr/index.md)解释设计取舍，不替代上面的行为规格。
- 在独立的 Draft 工作区试用本目录文档时，先按[迁移参考](../../skills/draft/references/migration.md#迁移参考)建立候选根，再复制所需文档，补齐页面头部、父级和导航。迁入范围内的相对链接应指向对应的副本；指向范围外的链接保留可验证的原始来源。完成检查后再登记候选根，仓库中的规格正文及现行入口仍按仓库规则维护。
