# Managed Check 运行时边界

在现有选择器认证受管根后，CLI 对该规范绝对根调用一次 `RuntimeFactory.for_root`，然后用仅含 Check 判别字段的内部请求调用绑定对象的 `read`。构造不重选根、不写入、不推进生命周期；根选择失败不创建运行时，也不退回其他候选。

运行时沿用当前 checker 的读取和索引维护。Check 不推进到期回收；普通 `wiki check` 不进入这个受管边界。现有过滤、分页、投影、输出通道与退出码均不变。已有领域错误仍由 CLI 转成原信封；不在此切片改变操作系统异常行为。

这只是 [R-INTERFACE](../../../specs/runtime/interface.md) 的局部接入。它保留现有 CLI 与目标 [Check 合同](../../../specs/draft/query-check-and-output.md) 间的兼容差距，未把过滤或 cursor 移入 runtime。[R-LIFECYCLE](../../../specs/runtime/lifecycle-and-handoff.md) 的 Check 不自动推进规则不变。见[讨论](../../../discussions/managed-check-runtime.md)。

例如显式传入不存在的根时，即使环境值指向有效根，也仍返回现有 `root.not_found`，且根绑定入口不会被调用。正常根会经绑定读取既有报告，其后由 CLI 输出原样。
