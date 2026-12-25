# 正式 Wiki 的逐条非法关系修复

## 为什么改

正式根的健康检查在关系删除规划前就阻止修复。已有两处错误时，Agent 无法用原命令只删除其中明确点名的一处。

## 这次改什么

继续使用 `draft relation remove`，允许只移除点名的既有错误且不新增其他错误。保留普通业务写入的完整健康门槛，不改变候选根行为或根恢复准入。

## 哪些规格需要新增或更新

更新[状态与关系](../../spec/draft/status-and-relations.md)、[页面编辑](../../spec/draft/page-edits.md)及[运行时准入](../../spec/runtime/admission-and-effects.md)相关契约，详见[逐条修复目标规格](specs/legacy-relation-repair.md)。

## 这次改动会影响什么

Agent 可以逐条修复已知关系错误，不需要先修完所有错误；其他旧诊断继续存在并可查。

[讨论](../../discussions/spec-review-2026-12-17/spec-review-2026-12-17.md#逐条修复非法关系)
