# 区分核心写入未发生与结果未确认

来源：[2026-12-17 规格评审](spec-review-2026-12-17.md)。本页记录该主题的讨论与决定。

## Agent 必须区分两种核心写入失败

可证实操作未写入时，机器可读结果明确表示未写入；写入结果未确认时，结果要与前者不同，引导调用方按恢复指引处理并回读，再决定是否重试。进程没有返回结果，不能被当成没写过。具体验收覆盖写前拒绝和可能已写入但结果未确认两类；具体字段或错误码留待设计。依据：[页面编辑](../spec/draft/page-edits.md)、[恢复](../spec/runtime/recovery.md)、[错误与可观测性](../spec/runtime/errors-and-observability.md)。

现有 CLI 已复现：在写入前和页面已改变后注入相同的日志 I/O 错误，两个响应都是退出 4、`runtime.os_error`，JSON 完全相同。只有第二个样本通过恢复和回读确认完成。见[证据](../proposals/current-spec-migration/inventory.md#第四批基线验证写入结果未确认)与[写入结果提案](../proposals/write-outcome-certainty/proposal.md)。字段和编码为后续设计，不据此更新现行规格。
