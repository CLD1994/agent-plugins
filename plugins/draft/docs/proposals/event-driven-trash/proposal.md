# 让到期回收内容由插件按事件维护

## 为什么改

普通写命令可能在拒绝请求之前交接另一篇到期笔记。调用者无法仅凭这次目标写入的结果判断无关的回收动作是否发生。

## 这次改什么

记录首版的已确认行为：不常驻、不定时；旧库继续其既有能力，新库由维护者开启；启用后保留原查询触发，受管正式写入确认成功后也发维护事件。业务结果与插件结果独立呈现。细节见[目标规格](specs/trash-maintenance.md)和[讨论决定](../../discussions/event-driven-trash.md#正式执行何时顺带推进无关回收项)。

## 哪些规格需要新增或更新

更新[生命周期与交接](../../spec/runtime/lifecycle-and-handoff.md#自动生命周期与交接)、[回收与恢复](../../spec/draft/trash-and-restore.md)相关契约，详见[回收维护目标规格](specs/trash-maintenance.md)。

## 这次改动会影响什么

旧库沿用既有维护能力；新库由维护者主动启用。核心操作成功不因独立维护失败而撤销。

[讨论](../../discussions/event-driven-trash.md) · [设计](design.md)
