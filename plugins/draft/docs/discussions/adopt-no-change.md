# 重试登记时，现行规格与实现不一致

2026 年 12 月 17 日。由[规格评审](spec-review-2026-12-17/spec-review-2026-12-17.md)发现的独立问题。

登记命令 `draft adopt` 将候选根转换为正式根。假设第一次登记已经提交，但 Agent 没收到成功结果。再次运行时，[生命周期规格](../spec/draft/lifecycle.md)规定：如果确认是同一个正式根，而且没有待恢复操作或独立的前置错误，返回「已登记，无变化」，不创建新操作。评审基线上的[实现](https://github.com/CLD1994/agent-plugins/blob/122ddb21aaf89d5de12e91e76eaaff579545244f/plugins/draft/skills/draft/scripts/runtime/src/draft/lifecycle.py#L98-L126)却在读到正式根后立即抛出 `adopt.already_registered`。已在 Linux 隔离环境以提交 `122ddb21` 和锁定依赖实跑公开 CLI：候选根首次 `draft adopt --json` 退出 `0`；对该根再运行，或对直接初始化为正式根的目录运行，均退出 `2` 并返回 `adopt.already_registered`。对比前后的目录清单及文件字节摘要，两次错误调用都没有更改目录或文件。所测是基线差距，不是修复后的验收结果。

**已确认：**让实现遵循现有契约，不把重复登记变成再次验收整个 Wiki。首次登记仍做完整检查；根身份无法确认或恢复未完成时仍拒绝，不能用「无变化」遮住。后续用公开 CLI 验收：完成首次登记后重试得到无变化且不改文件；有恢复现场时不冒充成功。该缺口由[重复登记提案](../proposals/adopt-no-change/proposal.md)承接。候选已在 Linux 验证：健康登记身份可无变化返回；仍有恢复锁、无锁残留或根身份变化时拒绝。成功与失败均未改现场，验收细节见提案。

## 早期讨论的依据

[新建、接管和迁移的原始讨论](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/13-managed-notebook-root/13-2-init-adopt-migrate-boundaries.md)按是否改写既有 Markdown 区分三个操作，用户确认显式分开；接管只验证和登记。原讨论没有明确重复登记的结果，12 月评审从现行规格及基线实测确认此项差距。
