# 让 Draft 的结论汇总响应来源变化

## 为什么改

[目标规格](specs/conclusions-refresh.md) · [共享事件架构讨论](../../discussions/plugin-architecture/plugin-architecture.md) · [项目讨论](../../discussions/reactive-conclusions.md#结论汇总由插件响应维护) · [旧行为实测](../current-spec-migration/inventory.md#第二批基线验证结论汇总与查询副作用)

## 这次改什么

维护者启用后，由结论汇总插件响应来源变更；在明确请求最新汇总时核对来源并补齐。核心页面操作的成功不依赖汇总写回成功。不增加后台监听，不让 `draft check` 写回汇总。

## 哪些规格需要新增或更新

更新[结论快照](../../spec/draft/conclusions.md)和[查询、检查与输出](../../spec/draft/query-check-and-output.md)，目标行为见[结论汇总规格](specs/conclusions-refresh.md)。

## 这次改动会影响什么

维护者按需启用汇总；直接读取 Markdown 文件不会触发更新。明确请求最新汇总时，只有能确认已经保存的当前结果才返回。

[讨论](../../discussions/reactive-conclusions.md) · [插件架构](../../discussions/plugin-architecture/plugin-architecture.md)
