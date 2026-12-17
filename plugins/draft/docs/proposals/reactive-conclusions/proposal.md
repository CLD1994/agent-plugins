# 让 Draft 结论汇总响应页面变更

结论汇总是来源页面的派生文件。维护者启用后，应在来源发生变化时自动维护，且不让汇总失败撤销已经成功的页面操作。

[目标规格](specs/conclusions-refresh.md) · [共享事件架构讨论](../../discussions/plugin-event-architecture.md) · [项目讨论](../../discussions/current-spec-review.md#结论汇总由插件响应维护) · [旧行为实测](../current-spec-migration/inventory.md#第二批基线验证结论汇总与查询副作用)

本提案不把 `draft check` 改成汇总写回入口，不加入常驻监听，不更改回收交付或普通 Markdown 阅读器的行为。入口和失败输出仍待设计；尚未实现、未验收，也没有同步现行规格。
