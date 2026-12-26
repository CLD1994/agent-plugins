# Draft 规格评审（2026 年 12 月 17 日）

以主线 [`122ddb21`](https://github.com/CLD1994/agent-plugins/tree/122ddb21aaf89d5de12e91e76eaaff579545244f/plugins/draft/docs/spec) 的 22 份规格为评审对象。

## 评审关注点

现行入口同时承载使用者行为、集成协议、内部实现与验证、贡献治理。评审要把这些内容放回各自职责，不丢掉调用方依赖的保证，也不把内部实现当成公共接口。

## 规格的组织和迁移

2026 年 12 月 17 日确认：现行规格收录已经核验生效的行为。已经确认但尚未兑现的行为，在相应提案的目标规格中维护，并链接原始决定和差距证据；只有提案范围整体实现并验收、获准同步后，才纳入现行规格。实施证据不足时标为待核验，不把它猜成已实现或未实现。旧基线保持可追溯，不删除历史决定，也不把眼下的缺陷改写成承诺。例如重复登记应返回「已登记，无变化」仍是要兑现的契约，当时的代码报错不算新的行为承诺。

## 评审发现与决定

### 重复登记

首次 `draft adopt` 已完成但 Agent 未收到结果时，再次登记同一个正式根应返回「已登记，无变化」。现行规格已有此约定，旧实现却返回 `adopt.already_registered`。决定修复实现，而非降低规格要求；首次登记仍须完整检查，有待恢复操作或无法确认根身份时仍拒绝。见[基线实测](baseline-verification.md#重复登记)、[根生命周期](https://github.com/CLD1994/agent-plugins/blob/dd37f3eedfc15c0b73cb1bad5ec21858a4a7a4fa/plugins/draft/docs/spec/draft/lifecycle.md)及[实际修复](https://github.com/CLD1994/agent-plugins/commit/86ea5c24602364859c74e08b18ef2ca81c29fa32)。

### 空主题的自动收拢

结构操作只自动收拢本次操作造成的空主题，不顺手整理原本就为空的主题。收拢应保留正文、维护指向原页面的链接，并在预演中列出影响。不能只凭物理目录消失判断父主题已无子页，也不能只用断链数验证链接仍指向原目标。

确认保留正式根的检查门槛：如果「测试」在操作前已经为空，即使要移动的是「部署」的子页，预演和执行也应因 `hub.empty` 拒绝，不写文件、不替用户收拢「测试」。维护者先独立修复旧错误，再重试移页。候选根的行为不变。见[结构规格](https://github.com/CLD1994/agent-plugins/blob/dd37f3eedfc15c0b73cb1bad5ec21858a4a7a4fa/plugins/draft/docs/spec/draft/structure.md)、[实测对照](baseline-verification.md#第一批基线验证登记恢复与结构操作)和[早期自动收拢的取舍](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/12-10-empty-hub-collapse.md)。

### 依据与质疑的关系语义

B 的设计以资料 A 为依据，因此 B 依赖 A。发现 A 不足以支持 B 时，应以记录发现和理由的讨论 C 质疑 B，而不是把 A 当成质疑的发起方。这次核对明确了三者的职责，不决定多种主动关系组合成环时的处理方式。见[状态与关系规格](https://github.com/CLD1994/agent-plugins/blob/dd37f3eedfc15c0b73cb1bad5ec21858a4a7a4fa/plugins/draft/docs/spec/draft/status-and-relations.md)及[早期关系类型讨论](https://github.com/CLD1994/agent-plugins/blob/462459aefc6cb14fe264754ba52f4b51ee04642a/docs/discussion/2026-07-18-recursive-discussion-notebook-skill/04-relationship-types.md)。

### 逐条修复非法关系

正式根的健康检查会阻止删除已知非法关系。例如 A 依赖已经不存在的 X，C 依赖已经不存在的 Y，调用方只要求删除 A 对 X 的依赖。确认允许这次窄范围修复，其他旧错误仍报告；普通业务写入不使用该例外。

- 只移除 A → X，保留 C → Y：允许。
- 移除 A → X 的同时引入 A → Z（Z 不存在）：拒绝且不写入，即使错误数量、错误码和报错页面均未改变。
- 移除 A → X 时，重复写入 C → Y 或修改无关内容：拒绝且不写入。

诊断顺序和行号变化不算新增错误。验证既要确认没有新增违规，也要确认只改了本次允许修改的内容。见[基线实测](baseline-verification.md#第三批基线验证逐条关系修复)、[逐条修复规格](https://github.com/CLD1994/agent-plugins/blob/dd37f3eedfc15c0b73cb1bad5ec21858a4a7a4fa/plugins/draft/docs/spec/draft/query-check-and-output.md#逐条修复非法关系)与[实际修复](https://github.com/CLD1994/agent-plugins/commit/4bd5f9abae75d3acb3ac3570645df54bdaded52d)。

### 写入结果未确认

旧 CLI 在写入前发生日志 I/O 错误，以及页面已改变但操作还未确认时，返回完全相同的 JSON。Agent 因此无法判断能否重试。确认区分可证实未写入与写入结果未确认；对于后者先按恢复指引查证实际结果，再决定是否重试。进程没有返回结果不能证明没有写入。见[故障实测](baseline-verification.md#第四批基线验证写入结果未确认)、[写入结果规格](https://github.com/CLD1994/agent-plugins/blob/dd37f3eedfc15c0b73cb1bad5ec21858a4a7a4fa/plugins/draft/docs/spec/runtime/errors-and-observability.md#受管页面写入失败的结果确定性)及[实际修复](https://github.com/CLD1994/agent-plugins/commit/5cc6eb547b70576fb9493c20dcadab19e2de8818)。

### 预演与回收交接

受管 CLI 的有效预演与缺页预演都曾触发无关到期回收项的交接，违反所有预演不自动交接的现行约定。确认修复此入口，普通查询和正式执行的推进策略另行讨论。见[基线实测](baseline-verification.md#第五批基线验证受管预演与回收交接)、[实际修复](https://github.com/CLD1994/agent-plugins/commit/0363a8bba7b172137b3dc1ae376675ebab7128d8)及[到期回收内容的推进](../event-driven-trash.md)。

## 进一步展开的讨论

评审中有两项业务行为需要重新设计，另行讨论其触发条件、失败处理和使用方式：

- [结论汇总的响应维护](../reactive-conclusions.md)
- [到期回收内容的推进](../event-driven-trash.md)

两项能力都需要扩展机制，因此又展开了[插件架构](../plugin-architecture/plugin-architecture.md)讨论。

[基线对照](baseline-verification.md)保存实测证据；已经核验的行为由对应现行规格维护，仍需推进的变更见相关提案。
