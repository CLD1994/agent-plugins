# Draft 规格迁移清单

记录历史规格分流和核验，不是新的规格入口。按 [迁移提案](proposal.md) 处理旧入口的 22 份文档。表里的去向是按责任划分的建议；一份旧文档可分出多个部分，不等于该文件的每条承诺都已核验。

每组同步前先核对原承诺、公开入口与验收证据。已核实生效的行为归现行规格；已确认但未达成的行为归相应目标规格；证据不足先待核验。现行规格只留下真正影响使用者或调用方的行为，治理、内部做法和验收材料有独立入口。历史引用保留原版本定位。

## 已完成分流的样例

- [重复登记提案](../adopt-no-change/proposal.md)：公开 CLI 已核验当前实现与旧承诺不符，进入待补齐的目标规格。其修复已进入父分支（[提交](https://github.com/CLD1994/agent-plugins/commit/86ea5c2)）；目标规格仍需按约定完成同步。

## 2026 年 12 月 17 日的逐文件分流建议

| 旧文档 | 建议归属 | 迁移时的首个核对点 |
| --- | --- | --- |
| [index.md](../../spec/index.md) | 入口 | 只保留按能力和调用方查阅的导航；试用步骤给使用指南，治理给贡献入口。 |
| [governance/authority.md](../../governance/authority.md) | 贡献治理与出处 | 保留权威来源和发生冲突时的处置；审批、签署与来源资格不作为 CLI 行为。 |
| [governance/migration.md](../../governance/migration.md) | 迁移记录与治理 | 保留切换条件及原出处，区分本次规格迁移与使用者登记 Wiki。 |
| [governance/feature-specs.md](../../governance/feature-specs.md) | 提案与任务协作约定 | 以提案及目标规格承载变更正文；任务记录链接它，不再复制第二份行为定义。 |
| [governance/contract-register.md](../../governance/contract-register.md) | 追溯登记与验收索引 | 保留契约定位和签署出处；无待决记录不等于通过验收。 |
| [draft/lifecycle.md](../../spec/draft/lifecycle.md) | 登记与根状态规格 | 整理候选、已登记、待恢复的可见行为。重复登记已实测不符，按单独目标规格处理。 |
| [draft/pages-and-navigation.md](../../spec/draft/pages-and-navigation.md) | 页面与导航规格 | 把根页、保留路径、叶页与主题入口分类写成互斥规则，保留用户可编辑的格式。 |
| [draft/status-and-relations.md](../../spec/draft/status-and-relations.md) | 状态与关系规格 | 保留状态、主动关系及反向记录的区别；验证混合关系环是否有实际冲突，不先改判定。 |
| [draft/resources-and-links.md](../../spec/draft/resources-and-links.md) | 链接与资源规格 | 写通用路径分类与保留路径的优先级，区分目标不存在、不可用和不是受管理页面。 |
| [draft/page-edits.md](../../spec/draft/page-edits.md) | 页面编辑规格 | 分清明确未写入与结果未确认；只在状态与关系的责任页定义其语义。 |
| [draft/structure.md](../../spec/draft/structure.md) | 结构操作规格与验收 | 保留路径、改链、收拢的一致性承诺；把证据格式和细部顺序放设计。收拢范围已有讨论决定，需验证后同步。 |
| [draft/trash-and-restore.md](../../spec/draft/trash-and-restore.md) | 回收与恢复规格 | 按未找到、记录损坏、可信终态区分结果；把持久记录和对外交付内部步骤留给设计或相应接口。 |
| [draft/query-check-and-output.md](../../spec/draft/query-check-and-output.md) | 查询行为与诊断接口 | 在调用入口明确副作用；稳定诊断字段单列。对比窄修复与普通写入门禁，不把二者混写。 |
| [draft/conclusions.md](../../spec/draft/conclusions.md) | 现行手动结论快照、与插件目标分开 | 旧行为和出处可追溯；插件 opt-in、自动刷新、写回失败边界已在讨论确认，不能视作交付。 |
| [delivery/plugin-and-entrypoints.md](../../spec/delivery/plugin-and-entrypoints.md) | 使用入口与公开边界 | 保留宿主、技能、CLI 入口和能观察到的失败；依赖方向与构建检查留给设计和测试。 |
| [runtime/interface.md](../../spec/runtime/interface.md) | 集成接口 | 把 CLI 参数、对外请求和稳定结果分开导航；内部组装不在公共合同。 |
| [runtime/initialization-and-platform.md](../../spec/runtime/initialization-and-platform.md) | 初始化和平台支持规格 | 保留平台拒绝和创建后的可见状态；把文件保存次序和故障注入方式放设计与测试。 |
| [runtime/admission-and-effects.md](../../spec/runtime/admission-and-effects.md) | 调用准入和可见副作用 | 区分普通准入、目标明确的窄修复和后台维护；用 DryRun 与 Execute 分别对照。 |
| [runtime/authority-and-projections.md](../../spec/runtime/authority-and-projections.md) | 事实权威、读取结果与内部设计 | 保留结果与恢复义务；暂存格式和检查算法留给设计，先识别不符再判断能否推进。 |
| [runtime/lifecycle-and-handoff.md](../../spec/runtime/lifecycle-and-handoff.md) | 回收推进与外部交付规格 | 保留触发调用、时限、结果未知和重试边界；锁与暂存方式移到设计。 |
| [runtime/recovery.md](../../spec/runtime/recovery.md) | 恢复规格与内部设计 | 保留可恢复、受阻、无待处理的区别，以及不重复外部动作的承诺；内部文件证据规则单列。 |
| [runtime/errors-and-observability.md](../../spec/runtime/errors-and-observability.md) | 机器输出与退出码接口 | 保留公开错误码及触发条件；验证退出码摘要与实例一致，不借文档迁移修改接口。 |

## 2026 年 12 月 26 日目录与实现核对

- 父分支起点 `2519c6b9e790ca04d2d8fbaad2a318bfbaaf7b33` 的 22 份规格与 `122ddb21aaf89d5de12e91e76eaaff579545244f` 相同。
- 四份治理文档及其来源登记移到 [governance](../../governance/index.md)。17 份行为及接口规格仍保留原路径和行为正文，入口按职责重新组织。
- [提案索引](../index.md)区分已进入本分支的实现、仍在独立分支推进的工作与没有完成规格同步的目标。这个目录整理不表示 17 份规格的每条行为已重新验收，不假造缺失的历史讨论。
- 原始讨论通过[固定历史来源](../../discussions/index.md#历史讨论来源)回查；具体的验证过程、旧版条件和数据保留在以下记录。后续针对行为语义的修改按提案整体核对和批准，不由于文档移位而改变。
- 在该父分支源码上，使用已有 Linux Python 测试环境、通过 `PYTHONPATH` 导入本分支 runtime：普通 Markdown Wiki 的集成测试 82 项通过；受管 lifecycle、relation repair、write outcome、managed Check runtime 和 CLI 的集成测试 175 项通过。此检查不涉及联网测试、Windows、发布安装包或完整回归，也未逐一证明所有旧合同。
- 普通 Wiki 的 9 份目标规格仍独立放在对应提案下，已有实现提交和这次定向回归是下一轮同步核对的依据；待人类伙伴确认同步范围，不先把目标页复制进现行规格。

[基线对照记录](../../discussions/spec-review-2026-12-17/baseline-verification.md)保存各项历史验证结果。
