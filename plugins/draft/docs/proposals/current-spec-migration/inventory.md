# Draft 规格迁移清单

归属与核验草稿，不是新的规格入口。按 [迁移提案](proposal.md) 处理旧入口的 22 份文档。表里的去向是按责任划分的建议；一份旧文档可分出多个部分，不等于该文件的每条承诺都已核验。

每组同步前先核对原承诺、公开入口与验收证据。已核实生效的行为归现行规格；已确认但未达成的行为归相应目标规格；证据不足先待核验。现行规格只留下真正影响使用者或调用方的行为，治理、内部做法和验收材料有独立入口。历史引用保留原版本定位。

## 已完成分流的样例

- [重复登记提案](../adopt-no-change/proposal.md)：公开 CLI 已核验当前实现与旧承诺不符，进入待补齐的目标规格，不改写成现行行为。修复尚未开始。

## 逐文件分流候选

| 旧文档 | 建议归属 | 迁移时的首个核对点 |
| --- | --- | --- |
| [index.md](../../spec/index.md) | 入口 | 只保留按能力和调用方查阅的导航；试用步骤给使用指南，治理给贡献入口。 |
| [governance/authority.md](../../spec/governance/authority.md) | 贡献治理与出处 | 保留权威来源和发生冲突时的处置；审批、签署与来源资格不作为 CLI 行为。 |
| [governance/migration.md](../../spec/governance/migration.md) | 迁移记录与治理 | 保留切换条件及原出处，区分本次规格迁移与使用者登记 Wiki。 |
| [governance/feature-specs.md](../../spec/governance/feature-specs.md) | 提案与任务协作约定 | 以提案及目标规格承载变更正文；任务记录链接它，不再复制第二份行为定义。 |
| [governance/contract-register.md](../../spec/governance/contract-register.md) | 追溯登记与验收索引 | 保留契约定位和签署出处；无待决记录不等于通过验收。 |
| [draft/lifecycle.md](../../spec/draft/lifecycle.md) | 登记与根状态规格 | 整理候选、已登记、待恢复的可见行为。重复登记已实测不符，按单独目标规格处理。 |
| [draft/pages-and-navigation.md](../../spec/draft/pages-and-navigation.md) | 页面与导航规格 | 把根页、保留路径、叶页与主题入口分类写成互斥规则，保留用户可编辑的格式。 |
| [draft/status-and-relations.md](../../spec/draft/status-and-relations.md) | 状态与关系规格 | 保留状态、主动关系及反向记录的区别；验证混合关系环是否有实际冲突，不先改判定。 |
| [draft/resources-and-links.md](../../spec/draft/resources-and-links.md) | 链接与资源规格 | 写通用路径分类与保留路径的优先级，区分目标不存在、不可用和不是受管理页面。 |
| [draft/page-edits.md](../../spec/draft/page-edits.md) | 页面编辑规格 | 分清明确未写入与结果未确认；只在状态与关系的责任页定义其语义。 |
| [draft/structure.md](../../spec/draft/structure.md) | 结构操作规格与验收 | 保留路径、改链、收拢的一致性承诺；把证据格式和细部顺序放设计。收拢范围已有讨论决定，需验证后同步。 |
| [draft/trash-and-restore.md](../../spec/draft/trash-and-restore.md) | 回收与恢复规格 | 按未找到、记录损坏、可信终态区分结果；把持久记录和对外交付内部步骤留给设计或相应接口。 |
| [draft/query-check-and-output.md](../../spec/draft/query-check-and-output.md) | 查询行为与诊断接口 | 在调用入口明确副作用；稳定诊断字段单列。对比窄修复与普通写入门禁，不把二者混写。 |
| [draft/conclusions.md](../../spec/draft/conclusions.md) | 结论插件的待补齐目标 | 旧行为和出处可追溯；插件 opt-in、自动刷新、写回失败边界已在讨论确认，不能视作交付。 |
| [delivery/plugin-and-entrypoints.md](../../spec/delivery/plugin-and-entrypoints.md) | 使用入口与公开边界 | 保留宿主、技能、CLI 入口和能观察到的失败；依赖方向与构建检查留给设计和测试。 |
| [runtime/interface.md](../../spec/runtime/interface.md) | 集成接口 | 把 CLI 参数、对外请求和稳定结果分开导航；内部组装不在公共合同。 |
| [runtime/initialization-and-platform.md](../../spec/runtime/initialization-and-platform.md) | 初始化和平台支持规格 | 保留平台拒绝和创建后的可见状态；把文件保存次序和故障注入方式放设计与测试。 |
| [runtime/admission-and-effects.md](../../spec/runtime/admission-and-effects.md) | 调用准入和可见副作用 | 区分普通准入、目标明确的窄修复和后台维护；用 DryRun 与 Execute 分别对照。 |
| [runtime/authority-and-projections.md](../../spec/runtime/authority-and-projections.md) | 事实权威、读取结果与内部设计 | 保留结果与恢复义务；暂存格式和检查算法留给设计，先识别不符再判断能否推进。 |
| [runtime/lifecycle-and-handoff.md](../../spec/runtime/lifecycle-and-handoff.md) | 回收推进与外部交付规格 | 保留触发调用、时限、结果未知和重试边界；锁与暂存方式移到设计。 |
| [runtime/recovery.md](../../spec/runtime/recovery.md) | 恢复规格与内部设计 | 保留可恢复、受阻、无待处理的区别，以及不重复外部动作的承诺；内部文件证据规则单列。 |
| [runtime/errors-and-observability.md](../../spec/runtime/errors-and-observability.md) | 机器输出与退出码接口 | 保留公开错误码及触发条件；验证退出码摘要与实例一致，不借文档迁移修改接口。 |

## 第一批基线验证：登记、恢复与结构操作

Linux，固定基线 `122ddb21`，从锁定依赖安装后运行。登记与恢复相关集成测试 **39 项通过**；结构与移页相关集成测试 **91 项通过**。这些是旧实现的测试结果，不是全部规格的验收。例如，旧登记测试把「对已登记根返回错误」写作预期，不能据其通过来认定它符合目标规格。

| 隔离 Wiki 的公开 CLI 场景 | 基线结果 |
| --- | --- |
| 已登记根；「测试」有子页，没有 `hub.empty` | 预演和执行成功；「部署」收拢为单页，两个引用中只改「部署」的目标。 |
| 已登记根；「测试」在操作前就为空 | 预演和执行均拒绝，退出 `2`、错误 `hub.empty`；文件内容未变化。 |
| 候选根；「测试」在操作前就为空 | 预演和执行成功；「部署」收拢并更新入链。「测试」入口文件字节和同一篇说明中的目标字符串保持不变。 |

三个场景的预演均未改文件内容。2026-12-17 确认保留正式根的检查门槛：先单独修复旧错误，再重试移页；不因同一次移页自动整理旧空主题。此项门槛与此处的 Linux 基线观察一致，并非待实现的变更。见[决定与验收场景](../../discussions/current-spec-review.md#自动收拢只处理本次操作造成的空主题)。测试未覆盖其他平台或所有多层收拢情形。

## 第二批基线验证：结论汇总与查询副作用

同一 Linux 基线 `122ddb21`、锁定依赖。结论与查询的现有集成测试共 **49 项通过**。另单独核验两条入口：

| 场景 | 实测 | 迁移处置 |
| --- | --- | --- |
| 已登记根中已有确认页 A 的汇总，再确认 B | 确认 B 成功；`conclusions.md` 的内容摘要不变。运行 `draft check` 后仍不变。只有显式 `generate-conclusions` 才把 B 写入。 | 这是现有的手工生成基线，不能标为已交付的插件响应维护。目标行为见[项目讨论](../../discussions/current-spec-review.md#结论汇总由插件响应维护)。 |
| 同一已登记根里有一个到期的回收包，先调用 `check`，再调用 `query page index.md` | 两次调用都成功；前者没有交付尝试，后者调用交付适配器一次。验证使用隔离夹具与替身，不产生真实交付；查询返回不含交付列表。 | 与已确认的查询可顺带推进一致；迁移时在调用方入口写清副作用，不把整个查询或此次测试描述成一次真实对外交付。 |

## 下一批核验

接着核验遗留非法关系的窄修复，以及恢复类结果的机器可读区分；登记、结构与结论组后续按本页证据补目标规格和回归场景。文档只移动或拆分已确认归属的片段；跨组引用最后回读。每组交付记录清楚标记已核验、待补齐、证据不足三类，不用整份文件的一次检查代替各行为的验收。
