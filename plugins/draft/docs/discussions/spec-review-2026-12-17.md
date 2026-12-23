# Draft 规格评审（2026-12-17）

评审以主线 `122ddb21` 的 [该版本的 22 份规格](https://github.com/CLD1994/agent-plugins/blob/122ddb21aaf89d5de12e91e76eaaff579545244f/plugins/draft/docs/spec/index.md)为基线。评审过程中的实测记录见[基线核验](../proposals/current-spec-migration/inventory.md)。本页记录评审范围和各项发现，具体决定由对应讨论维护。

## 评审关注点

现行入口同时承载使用者行为、集成协议、内部实现与验证、贡献治理。评审要把这些内容放回各自职责，不丢掉调用方依赖的保证，也不把内部实现当成公共接口。

## 迁移时区分现行规格与待补齐目标

**已确认：** 现行规格收录已经核验生效的行为。已经确认但尚未兑现的行为，在相应提案的目标规格中维护，并链接原始决定和差距证据；只有提案范围整体实现并验收、获准同步后，才纳入现行规格。实施证据不足时标为待核验，不把它猜成已实现或未实现。旧基线保持可追溯，不删除历史决定，也不把眼下的缺陷改写成承诺。例如重复登记应返回「已登记，无变化」仍是要兑现的契约，当前代码报错不算新的行为承诺。

[现行规格迁移提案草稿](../proposals/current-spec-migration/proposal.md)先用重复登记试走旧依据、缺口核验和目标规格的分流，不改变现行入口。

## 评审发现及独立讨论

- [结论汇总的插件式维护](reactive-conclusions.md)
- [到期回收项的插件式推进](event-driven-trash.md)
- [区分核心写入未发生与结果未确认](write-outcome-certainty.md)
- [逐条修复已有非法关系](repair-one-legacy-relation.md)
- [页面关系的语义](relation-semantics.md)
- [重复登记的结果](adopt-no-change.md)
- [移页与空主题收拢的范围](empty-topic-collapse.md)
- [预演的副作用边界](dry-run-no-trash-handoff.md)

## 功能插件的公共边界

回收推进和结论汇总的功能行为不是插件架构本身。蓝度要求单独讨论 [Draft 事件驱动架构、hook 生命周期和开放接口](plugin-architecture/plugin-architecture.md)，先定扩展边界再做实现计划。
