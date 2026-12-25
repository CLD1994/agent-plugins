# Draft 讨论

本目录按独立问题组织讨论。记录问题的背景、取舍和有出处的决定，不把已完成的规格或实现倒写成讨论过程。正式行为见[现行规格](../spec/index.md)，拟变更的行为见[提案](../proposals/index.md)。

## 讨论主题

- [规格评审（2026 年 12 月 17 日）](spec-review-2026-12-17/spec-review-2026-12-17.md)
- [插件架构](plugin-architecture/index.md)
- [结论汇总的响应维护](reactive-conclusions.md)
- [到期回收内容的推进](event-driven-trash.md)
- [操作结果未确认](write-outcome-certainty.md)
- [逐条修复非法关系](repair-one-legacy-relation.md)
- [依据与质疑的关系语义](relation-semantics.md)
- [重复登记](adopt-no-change.md)
- [非根空主题的自动收拢](empty-topic-collapse.md)
- [预演与回收交接](dry-run-no-trash-handoff.md)
- [移页与同名链接目标的实验](plain-wiki-move-preview.md)

## 历史讨论来源

2026 年 7 月的递归讨论草稿记录仍可从 Git 历史核查。这些是实际留存的讨论记录，不是当前规格。旧的术语、布局和方案按当时的上下文阅读；不将未核验的早期决定自动转成现行行为。

- [原讨论总入口](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill.tmp.md)
- [问题背景与外部启发](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/00-background-and-evidence.md)
- [页面模型](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/02-page-model.md) · [递归拆分](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/03-recursive-splitting.md)
- [关系类型](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/04-relationship-types.md) · [链接与反向查找](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/05-links-and-backlinks.md)
- [维护触发与 Hook](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/06-2-maintenance-triggers-and-hooks.md)
- [多文件写入的崩溃恢复](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/10-maintenance-agent-launch/10-6-structural-operation-recovery.md)
- [回收记录的权威](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/10-maintenance-agent-launch/10-7-trash-authority.md) · [外部交接失败](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/10-maintenance-agent-launch/10-8-trash-handoff-failure.md)
- [空枢纽的自动降级](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/12-10-empty-hub-collapse.md)
- [受管根的登记](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/13-managed-notebook-root/index.md) · [新建、接管和迁移的边界](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/13-managed-notebook-root/13-2-init-adopt-migrate-boundaries.md)
- [完整原始讨论目录](https://github.com/CLD1994/agent-plugins/tree/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill)

如果需要追溯现有行为的来源、而没有找到原讨论，直接使用[行为合同登记](../governance/contract-register.md)列出的固定 Git 来源。没有证据的讨论经过保持未知。
