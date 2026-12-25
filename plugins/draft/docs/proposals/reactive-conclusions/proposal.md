# 让 Draft 的结论汇总响应来源变化

## 为什么改

结论汇总根据页面及关系生成。来源变化后，如果必须由 Agent 手动重建，旧的汇总可能继续把失效结论当成现行结论。

## 这次改什么

维护者启用后，由结论汇总插件响应来源变更；在明确请求最新汇总时核对来源并补齐。核心页面操作的成功不依赖汇总写回成功。不增加后台监听，不让 `draft check` 写回汇总。

## 哪些规格需要新增或更新

更新[结论快照](../../spec/draft/conclusions.md)和[查询、检查与输出](../../spec/draft/query-check-and-output.md)，目标行为见[结论汇总规格](specs/conclusions-refresh.md)。

## 这次改动会影响什么

维护者按需启用汇总；直接读取 Markdown 文件不会触发更新。明确请求最新汇总时，只有能确认已经保存的当前结果才返回。

[讨论](../../discussions/reactive-conclusions.md) · [插件架构](../../discussions/plugin-architecture/plugin-architecture.md)
