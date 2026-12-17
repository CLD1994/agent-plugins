# Draft 架构决策记录

这些记录说明设计取舍。当前行为及其验收条件以[现行设计规格](../specs/index.md)为准。

## 决策记录

- [0001 受协调 writer 的显式恢复边界](0001-coordinated-recovery-writers.md)
- [0002 采用 active lifecycle catalog 作为发现权威](0002-active-lifecycle-discovery.md)
- [0003 机器输出采用语义兼容](0003-machine-output-semantic-compatibility.md)
- [0004 运行时耐久记录只供 Draft 使用](0004-runtime-records-are-private.md)
- [0005 当前版本不承诺无人值守重试](0005-no-unattended-retry.md)
- [0006 操作身份由有效输入决定](0006-operation-identity-follows-effective-input.md)
- [0007 Handoff 适配器是私有实现边界](0007-handoff-adapter-is-private.md)
- [0008 查询来源范围随根状态变化](0008-query-source-domain-follows-root-state.md)
- [0009 区分证据不足与现场损坏](0009-distinguish-blocked-recovery-from-corruption.md)
- [0010 分页使用绑定 snapshot 的不透明游标](0010-pagination-uses-snapshot-bound-cursors.md)
- [0011 Check 是稳定诊断门禁](0011-check-is-a-diagnostic-gate.md)
- [0012 页面头部使用 YAML frontmatter](0012-page-metadata-uses-yaml-frontmatter.md)
