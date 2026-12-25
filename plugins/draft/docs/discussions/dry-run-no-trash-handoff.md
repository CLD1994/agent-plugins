# 预演不该触发无关的回收交接

2026 年 12 月 17 日。由[规格评审](spec-review-2026-12-17/spec-review-2026-12-17.md)发现的独立问题。

这不是新的产品取舍：[现行规格](../spec/runtime/lifecycle-and-handoff.md#自动生命周期与交接)已明确所有 DryRun 不自动交接。Linux 上，受管 CLI 候选 `5cc6eb5` 在有效和缺页的状态预演中均触发了一次交接。只修正受管预演进入自动推进的边界，保留普通查询，正式执行前置顺序单列待查。详见[基线对照](spec-review-2026-12-17/baseline-verification.md#第五批基线验证受管预演与回收交接)和[修复提案](../proposals/dry-run-no-trash-handoff/proposal.md)。
