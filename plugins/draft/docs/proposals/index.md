# Draft 变更提案

提案负责说明变更的目的、范围及影响；目标规格约定这次交付的行为，设计解释做法和取舍。工作证据放在实施记录或 Git 提交中，不是提案正文。现行规格见[规格入口](../spec/index.md)。

## 普通 Markdown Wiki

以下能力已有实现提交进入本分支，但目标规格尚需按完整验收和批准流程同步；不能因代码存在就标记为已同步。

| 提案 | 实现提交 |
| --- | --- |
| [链接检查](plain-wiki-check/proposal.md) | [4e1baf1](https://github.com/CLD1994/agent-plugins/commit/4e1baf1477739475209e3854e81a7a97d40cc440) |
| [移页预演](plain-wiki-move-preview/proposal.md) | [4c2d0fc](https://github.com/CLD1994/agent-plugins/commit/4c2d0fc177acd844c2cac849b12c4b3575a5a9ad) |
| [可恢复移页](plain-wiki-move-apply/proposal.md) | [b6d0647](https://github.com/CLD1994/agent-plugins/commit/b6d0647cd74914ea13068178cf899486fc0bd05e) |
| [读取和搜索](plain-wiki-read-search/proposal.md) | [7529d26](https://github.com/CLD1994/agent-plugins/commit/7529d26de1e3532961c9800b7205f021f21d9376) |
| [单篇写入](plain-wiki-write/proposal.md) | [7529d26](https://github.com/CLD1994/agent-plugins/commit/7529d26de1e3532961c9800b7205f021f21d9376) |
| [入链](plain-wiki-backlinks/proposal.md) | [a9be511](https://github.com/CLD1994/agent-plugins/commit/a9be511d773a377ac2687a2bcc6b18711eb17ba9) |
| [追加](plain-wiki-append/proposal.md) | [44d494e](https://github.com/CLD1994/agent-plugins/commit/44d494e330e7f545db6a8862731e473c487877fb) |
| [入口可达性](plain-wiki-reachability/proposal.md) | [c4a6fa4](https://github.com/CLD1994/agent-plugins/commit/c4a6fa4ded11693a3e73612d7ba8cd68119197bd) |
| [标题链接检查](plain-wiki-heading-anchors/proposal.md) | [05ffa7f](https://github.com/CLD1994/agent-plugins/commit/05ffa7f396ca9890f4b24718a7e843c2f9ca5007) |

## 受管 Wiki 的操作与运行时

| 提案 | 本分支实现出处 |
| --- | --- |
| [重复登记](adopt-no-change/proposal.md) | [86ea5c2](https://github.com/CLD1994/agent-plugins/commit/86ea5c24602364859c74e08b18ef2ca81c29fa32) |
| [逐条非法关系修复](repair-one-legacy-relation/proposal.md) | [4bd5f9a](https://github.com/CLD1994/agent-plugins/commit/4bd5f9abae75d3acb3ac3570645df54bdaded52d) |
| [写入结果确定性](write-outcome-certainty/proposal.md) | [5cc6eb5](https://github.com/CLD1994/agent-plugins/commit/5cc6eb547b70576fb9493c20dcadab19e2de8818) |
| [预演不触发回收](dry-run-no-trash-handoff/proposal.md) | [0363a8b](https://github.com/CLD1994/agent-plugins/commit/0363a8bba7b172137b3dc1ae376675ebab7128d8) |
| [受管 Check 的运行时接入](managed-check-runtime/proposal.md) | [c1bff12](https://github.com/CLD1994/agent-plugins/commit/c1bff122faa52144e8b8b0403194606df835298c) |

上述实现出处不是当前版本的整体验收，也不表示目标规格已同步。

## 插件体系和业务功能

- [第三方插件体系](https://github.com/CLD1994/agent-plugins/blob/dot/draft-plugin-host/plugins/draft/docs/proposals/plugin-host-interface/proposal.md)：在专用提案分支维护。本分支保留分叉时的提案资料，实施及后续评审以专用分支为准。
- [结论汇总](reactive-conclusions/proposal.md)
- [到期回收维护](event-driven-trash/proposal.md)

## 规格组织

- [分离现行规格与待补齐目标](current-spec-migration/proposal.md)：核对历史规格、目标和实际验收，不通过整理文档改变命令行为。

## 实施记录

以下计划及历史验证保留在 `.scratch`；未完成的验收项不能从已有实现提交自动勾选。

- [让 Draft 重复登记返回无变化](../../../../.scratch/draft-adopt-no-change/implementation-plan.md)
- [普通 Wiki 的单篇创建和更新](../../../../.scratch/draft-plain-wiki-write/implementation-plan.md)
- [普通 Wiki 的正文读取和搜索](../../../../.scratch/draft-plain-wiki-read-search/implementation-plan.md)
- [让 Agent 判断失败的写入能否重试](../../../../.scratch/draft-write-outcome-certainty/implementation-plan.md)
- [普通 Wiki 的入口可达性](../../../../.scratch/draft-plain-wiki-reachability/implementation-plan.md)
- [追加普通 Wiki 笔记](../../../../.scratch/draft-plain-wiki-append/implementation-plan.md)
- [普通 Wiki 的移页预演](../../../../.scratch/draft-plain-wiki-move-preview/implementation-plan.md)
- [普通 Wiki 的可恢复移页](../../../../.scratch/draft-plain-wiki-move-apply/implementation-plan.md)
- [普通 Wiki 的入链查询](../../../../.scratch/draft-plain-wiki-backlinks/implementation-plan.md)
- [将受管 Check 接入根绑定运行时](../../../../.scratch/draft-managed-check-runtime/implementation-plan.md)
- [正式 Wiki 的逐条非法关系修复](../../../../.scratch/draft-repair-one-legacy-relation/implementation-plan.md)
- [普通 Wiki 的断链检查](../../../../.scratch/draft-plain-wiki-check/implementation-plan.md)
- [普通 Wiki 的标题链接检查](../../../../.scratch/draft-plain-wiki-heading-anchors/implementation-plan.md)
- [预演不触发回收交接](../../../../.scratch/draft-dry-run-no-trash-handoff/implementation-plan.md)
