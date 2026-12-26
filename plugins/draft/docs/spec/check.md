# Wiki 完整检查

Draft 可以检查受管 Wiki 的页面格式、层级与导航、状态、关系、资源链接、结论汇总及其管理信息。检查先完整扫描所需范围，再应用筛选及分页，不用缓存代替当前内容。

## 检查结果

`error` 表示已确认违反规则；`warning` 表示事实完整但可能不符合预期。不能确定来源内容或目标是否存在时，返回阻塞项，不把未知当成已确认违规。完整结果包括全部未过滤诊断的错误和警告计数，以及筛选后分页前的项目总数；不完整结果只返回阻塞项，不返回诊断或计数。

每条诊断含 `code`、`severity`、`path` 和 `message`；可以定位到直接原文行时附 `line`。按具体错误提供 `details`，只有确实可靠且相关的建议才提供 `suggestions`，不返回空建议数组。互相独立且可确认的错误分别报告；上游无法解析时不推断依赖该内容的下游问题。相同诊断去重，按路径、code、可选行号、reason 及对应其他公开详情排序。

## 诊断分类

下表列出能够确认的违规或警告及对应的机器分类。一个节点仅报告起直接作用的最具体错误。

| code | severity | `details.reason` 或触发范围 | 已认证事实或唯一领域入口 |
| --- | --- | --- | --- |
| `page.title_invalid` | `error` | `raw_html` | 页面一级标题含 CommonMark 原始 HTML 内联结构；[标题与链接文字](pages/format.md#页面标题)。`line` 指向该一级标题，`details` 只含 `reason`。 |
| `page.title_invalid` | `error` | `inline_structure` | 页面一级标题不含原始 HTML，但含 CommonMark 链接、图片、软/硬换行或其他不允许的内联结构；[标题与链接文字](pages/format.md#页面标题)。`line` 指向该一级标题，`details` 只含 `reason`。 |
| `page.frontmatter_invalid` | `error` | `missing` | 受管理页面缺少必需 YAML frontmatter；[页面头部与正文边界](pages/format.md#受管页面)。 |
| `page.frontmatter_invalid` | `error` | `delimiter_invalid` | frontmatter 首行或结束行不是只含 `---`；[页面头部与正文边界](pages/format.md#受管页面)。 |
| `page.frontmatter_invalid` | `error` | `yaml_invalid` | frontmatter 不是可解析的 YAML 文档；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.frontmatter_invalid` | `error` | `not_mapping` | YAML 文档根值不是映射对象；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.frontmatter_invalid` | `error` | `duplicate_key` | 顶层、关系成员或嵌套映射出现重复键；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.frontmatter_invalid` | `error` | `unsupported_feature` | 使用 YAML 注释、anchor、alias、merge key 或自定义 tag；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.frontmatter_invalid` | `error` | `unknown_key` | 顶层键不在 `status`、`note`、`parent`、`relations` 四键集合；键 `产出` 的专门事实见[页面头部键与输出边界](pages/format.md#页面头部信息)，其余键见[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.frontmatter_invalid` | `error` | `invalid_value_type` | `note` 是非 null 的非字符串值、`parent` 不是字符串，或 `relations` 外层不是列表；不用于 `status`、空 `note`、合法外层列表中的关系成员或其他已有专门分区；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.status_invalid` | `error` | `missing` | 受管理页面缺少必需 `status` 键；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.status_invalid` | `error` | `invalid_type` | `status` 值不是字符串；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.status_invalid` | `error` | `invalid_value` | `status` 字符串不属于 `pending`、`proposed`、`confirmed`、`superseded`、`closed`；[状态、关系与不变量](pages/relations.md#关系类型)。 |
| `page.note_invalid` | `error` | `empty` | 存在 `note`，但值为 YAML null 或空字符串；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.note_invalid` | `error` | `multiline` | `note` 值含换行；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.note_invalid` | `error` | `control_character` | `note` 值含控制字符；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.role_invalid` | `error` | `reserved_path` | 路径是保留且非法的 `pages/index.md`；[路径角色与不变量](pages/hierarchy.md#受管页面的层级)。 |
| `page.role_invalid` | `error` | `root_invalid` | 根页不是唯一合法的 `index.md` 根角色；[路径角色与不变量](pages/hierarchy.md#受管页面的层级)。 |
| `page.role_invalid` | `error` | `leaf_has_children` | 叶页面出现子页面命名空间或保留 `## 子主题`；[路径角色与不变量](pages/hierarchy.md#受管页面的层级)。 |
| `page.role_invalid` | `error` | `empty_non_root_hub` | 非根 hub 为空且尚未由 collapse 收敛；[路径角色与不变量](pages/hierarchy.md#受管页面的层级)。 |
| `page.parent_invalid` | `error` | `unexpected` | 根页出现不允许的 `parent`，或 parent 出现在不应有的页面；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.parent_invalid` | `error` | `missing` | 非根受管理页面缺少必需 `parent`；[路径角色与不变量](pages/hierarchy.md#受管页面的层级)。 |
| `page.parent_invalid` | `error` | `invalid_path` | `parent` 已认证为字符串，但不是规范的 Draft 根相对受管理页面路径；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `page.parent_invalid` | `error` | `mismatch` | `parent` 与物理父页或父页直接子导航不一致；[路径角色与不变量](pages/hierarchy.md#受管页面的层级)。 |
| `navigation.invalid` | `error` | `section_missing` | 页面缺少必需的唯一 `## 子主题` 小节；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `section_duplicate` | 页面出现重复 `## 子主题` 小节；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `content_invalid` | 导航小节含空行以外的段落、非规范列表项或嵌套内容；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `target_invalid` | 导航链接不是无 fragment 的直接子页面目标；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `child_missing` | 已认证直接子页面未在父导航中出现一次；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `child_duplicate` | 同一直接子页面在父导航中出现多次；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `unexpected_child` | 导航列出不属于该父页面直接子集合的页面；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `title_mismatch` | 导航标签解码值不等于子页面一级标题；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `navigation.invalid` | `error` | `conclusions_entry_invalid` | 结论制品生成状态与根导航保留项的存在、位置或固定形状不一致；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `relation.declaration_invalid` | `error` | `container_empty` | `relations` 出现空列表；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `relation.declaration_invalid` | `error` | `member_shape` | `relations` 列表成员不是恰含 `type`、`target` 的映射；命中后不再从该成员推断嵌套值问题；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `relation.declaration_invalid` | `error` | `type_unknown` | 形状合法的关系成员中，`type` 不是五个允许字符串之一，包括非字符串值；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `relation.declaration_invalid` | `error` | `target_path_invalid` | 形状合法的关系成员中，`target` 不是规范的 Draft 根相对 POSIX 受管理页面路径，包括非字符串值；[YAML 页面头部结构](pages/format.md#页面头部信息)。 |
| `relation.endpoint_invalid` | `error` | `target_missing` | 关系 target 页面不存在；[决策表、转换与提交](pages/relations.md#添加与删除)。 |
| `relation.endpoint_invalid` | `error` | `target_unmanaged` | 关系 target 虽有路径事实但不是受管理页面；[决策表、转换与提交](pages/relations.md#添加与删除)。 |
| `relation.endpoint_invalid` | `error` | `conclusions_endpoint` | 任一可变正式关系把 `conclusions.md` 作为 source 或 target；[状态、关系与不变量](pages/relations.md#关系类型)。 |
| `relation.pair_invalid` | `error` | `reverse_missing` | 成对关系缺少所需反向声明；[状态、关系与不变量](pages/relations.md#关系类型)。 |
| `relation.pair_invalid` | `error` | `reverse_mismatch` | 反向声明的 type 或端点不能与主动声明相反对应；[状态、关系与不变量](pages/relations.md#关系类型)。 |
| `relation.pair_invalid` | `error` | `reverse_duplicate` | 所需反向声明重复；[决策表、转换与提交](pages/relations.md#添加与删除)。 |
| `relation.graph_invalid` | `error` | `duplicate` | 同一正式关系声明重复；[状态、关系与不变量](pages/relations.md#关系类型)。 |
| `relation.graph_invalid` | `error` | `self_reference` | 正式关系的 source 与 target 相同；[状态、关系与不变量](pages/relations.md#关系类型)。 |
| `relation.graph_invalid` | `error` | `cycle` | 正式关系图形成环；[状态、关系与不变量](pages/relations.md#关系类型)。 |
| `relation.status_mismatch` | `error` | `supersedes` 目标状态不正确；不增加 `reason`。 | `supersedes` 关系的 target 未处于要求的 `superseded` 状态；[决策表、转换与提交](pages/relations.md#添加与删除)。 |
| `conclusions.conflict` | `error` | `file_exists` | 未生成状态下 `conclusions.md` 已存在；[显式生成决策表](conclusions.md#显式生成)。 |
| `conclusions.conflict` | `error` | `navigation_entry_exists` | 未生成状态下根导航已有结论保留项；[显式生成决策表](conclusions.md#显式生成)。 |
| `conclusions.invalid` | `error` | `frontmatter` | 已生成结论制品的 frontmatter 不是固定 `status: proposed`、`parent: index.md`；[固定文件形状](conclusions.md#生成内容)。 |
| `conclusions.invalid` | `error` | `structure` | 已生成结论制品缺少或增加固定标题、section、段落或列表结构；[固定文件形状](conclusions.md#生成内容)。 |
| `conclusions.invalid` | `error` | `member_missing` | 已认证应出现的确认或质疑成员缺失；[固定文件形状](conclusions.md#生成内容)。 |
| `conclusions.invalid` | `error` | `member_extra` | 结论制品出现没有对应已认证成员的条目；[固定文件形状](conclusions.md#生成内容)。 |
| `conclusions.invalid` | `error` | `member_duplicate` | 同一确认成员或质疑来源重复出现；[固定文件形状](conclusions.md#生成内容)。 |
| `conclusions.invalid` | `error` | `link_invalid` | 结论列表链接含图片、tooltip、fragment、错误目标或其他非固定链接形状；[固定文件形状](conclusions.md#生成内容)。 |
| `conclusions.invalid` | `error` | `order_invalid` | 确认成员、受质疑顶层或质疑来源不符合固定领域顺序；[固定文件形状](conclusions.md#生成内容)。 |
| `conclusions.invalid` | `error` | `artifact_missing` | 已生成状态缺少应存在的 `conclusions.md` 制品；[显式生成决策表](conclusions.md#显式生成)。 |
| `conclusions.invalid` | `error` | `navigation_entry_missing` | 已生成状态缺少根导航最后的结论保留项；[导航语法与顺序](pages/hierarchy.md#上级页面和导航)。 |
| `conclusions.invalid` | `error` | `span_unusable` | 无法从 CommonMark 结构唯一取得并映射结论条目的目标 span；[固定文件形状](conclusions.md#生成内容)。 |
| `resource.link_invalid` | `error` | `source_encoding` | source bytes 已稳定读取但不是合法 UTF-8；[稳定内容错误与事实不完整](links/references.md#目标存在情况)。 |
| `resource.link_invalid` | `error` | `target_encoding` | 本地 target 路径的百分号或 UTF-8 编码已稳定证明非法；[稳定内容错误与事实不完整](links/references.md#目标存在情况)。 |
| `resource.link_invalid` | `error` | `fragment_encoding` | fragment 的百分号或 UTF-8 编码已稳定证明非法；[稳定内容错误与事实不完整](links/references.md#目标存在情况)。 |
| `resource.link_invalid` | `error` | `target_unclassifiable` | 编码合法但 target 已稳定证明无法归入 `page`、`local` 或 `external`；[稳定内容错误与事实不完整](links/references.md#目标存在情况)。 |
| `resource.protected_target` | `error` | 规范化后目标进入 `.draft`；不增加 `reason`。 | 规范化 target 的第一个组件是 `.draft`；[目标分类算法](links/references.md#受管-wiki-的目标)。 |
| `resource.target_missing` | `warning` | 根内页面或本地资源已确认不存在；不增加 `reason`。 | 根内 `page` 或 `local` target 的存在性已稳定证明为缺失；[target_scope 与 target_state](links/references.md#目标存在情况)。 |

结论制品诊断描述被检查内容，不授权 Check 修复文件或导航，也不直接决定显式生成能否
重建其已拥有的输出。Check、显式生成和结构窄改写对既有制品的不同处理，统一消费
[既有制品的检查与使用](conclusions.md#与其他操作的关系)；正式根写入仍检查完整计划的
after-state，不能用待替换旧输出的诊断代替重建后的检查结果。
同一扫描若发现[生成输入事实集合](conclusions.md#显式生成)中的来源页面、必需导航
或关系违规，仍保留直接事实 owner 的 code；不能归入旧输出诊断或降级为事实不可取得。

同一个 YAML 节点只使用上表中最具体的一个触发分区，不再为同一根因增加通用诊断。解析或
成员形状不成立时，只报告能够直接认证的结构问题，不推断依赖它的嵌套值问题；不同节点上
彼此独立且可单独认证的问题仍分别报告。`status` 的缺失、类型和值域始终使用其三个专门分区；
`note`、`parent` 与 `relations` 按各登记行写明的外层类型、内容、路径和成员顺序分类。

在 `page.frontmatter_invalid` 的 `unknown_key` 分支中，若已认证顶层键为 `产出`，Check
投影的 `message` 必须包含键名 `产出`；原始位置使用顶层 `line`；`details` 只含
`reason: unknown_key`，不得增加 `details.key`，severity 保持既有 `error`。

Check `items` 中的诊断按 `path`、`code`、可选 `line`、`reason` 及该 code 登记的其余公开
details 字段排序；完全相同的已认证 Check 诊断（包括其作为 blocker 投影的同一诊断）只
保留一项。`message` 和 `suggestions` 只投影已认证事实，逐字文案不是机器协议。未知
frontmatter 键统一使用 `page.frontmatter_invalid`/`reason: unknown_key`。


## 写入前的完整检查

登记候选 Wiki 时，只有未过滤、未分页的完整检查没有阻塞项和错误时才能登记。已登记 Wiki 普通写入在执行前对完整计划的预期结果使用相同的检查。警告不阻止操作；结果不完整为 `runtime.closure_incomplete`，完整检查仍有错误为 `operation.check_failed`。筛选后的零错误、单页零错误或错误总数没有增加不能替代完整检查。只有页面关系规格规定的精确非法关系删除可适用例外。

重复登记不重新执行检查。检查不修复文件、关系、导航、回收内容或结论汇总，不隐式恢复待处理操作；最终扫描稳定时可维护可重建的索引，但不推进到期回收。最终扫描不稳定时不返回查询结果。

## 验收场景

- 覆盖诊断表的各 code、reason、severity、定位、可选建议及错误去重规则。
- 验证完整和不完整结果、过滤、总计数与分页互相一致；未知来源或目标不返回低估的诊断集合。
- 验证无过滤登记、已登记 Wiki 预期结果检查以及警告不阻止写入；核对精确非法关系修复例外。
- 确认检查不修复业务数据，不推进回收、不隐式恢复。
