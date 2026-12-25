# 让 Agent 判断失败的写入能否重试

## 为什么改

同一个 I/O 错误可能发生在写入之前，也可能发生在页面已改变但还没确认完成之后。基线的公开结果无法区分两者，Agent 可能因此重复执行已发生的操作。

## 这次改什么

改变受管页面新建、状态修改、关系添加与删除失败时的公开结果，区分可证实未写与结果尚未确认。不改成功响应、普通 Wiki 的协议或自动重试行为。

## 哪些规格需要新增或更新

更新[页面编辑](../../spec/draft/page-edits.md)、[恢复](../../spec/runtime/recovery.md)及[结果与错误](../../spec/runtime/errors-and-observability.md)相关约定，详见[写入结果目标规格](specs/write-outcome-certainty.md)。

## 这次改动会影响什么

Agent 在明确未写时可按错误原因决定是否重试，结果不明时先查证或恢复。目标写入未发生不等于整次命令没有其他副作用。

[讨论](../../discussions/spec-review-2026-12-17/spec-review-2026-12-17.md#写入结果未确认)
