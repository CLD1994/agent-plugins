# Draft 规格评审（2026 年 12 月 17 日）

以主线 [`122ddb21`](https://github.com/CLD1994/agent-plugins/tree/122ddb21aaf89d5de12e91e76eaaff579545244f/plugins/draft/docs/spec) 的 22 份规格为评审对象。

## 评审关注点

现行入口同时承载使用者行为、集成协议、内部实现与验证、贡献治理。评审要把这些内容放回各自职责，不丢掉调用方依赖的保证，也不把内部实现当成公共接口。

## 规格的组织和迁移

2026 年 12 月 17 日确认：现行规格收录已经核验生效的行为。已经确认但尚未兑现的行为，在相应提案的目标规格中维护，并链接原始决定和差距证据；只有提案范围整体实现并验收、获准同步后，才纳入现行规格。实施证据不足时标为待核验，不把它猜成已实现或未实现。旧基线保持可追溯，不删除历史决定，也不把眼下的缺陷改写成承诺。例如重复登记应返回「已登记，无变化」仍是要兑现的契约，当时的代码报错不算新的行为承诺。

[现行规格迁移提案](../../proposals/current-spec-migration/proposal.md)以重复登记为例核对旧约定、实际行为差距和目标规格。

## 评审发现的独立问题

- [结论汇总由插件响应维护](../reactive-conclusions.md)
- [Agent 必须区分两种核心写入失败](../write-outcome-certainty.md)
- [可以逐条移除已点名的非法关系](../repair-one-legacy-relation.md)
- [依据与质疑是两件事](../relation-semantics.md)
- [重试登记时，现行规格与实现不一致](../adopt-no-change.md)
- [自动收拢只处理本次操作造成的空主题](../empty-topic-collapse.md)
- [预演不该触发无关的回收交接](../dry-run-no-trash-handoff.md)
- [正式执行何时顺带推进无关回收项](../event-driven-trash.md)

- [插件架构](../plugin-architecture/plugin-architecture.md)：回收推进和结论汇总的功能行为不是插件架构本身，扩展边界单独讨论。

[逐文件分流](../../proposals/current-spec-migration/inventory.md)记录规格的责任归属；[基线对照](baseline-verification.md)保存本次评审核对的实测证据。具体行为的改变由各提案维护。
