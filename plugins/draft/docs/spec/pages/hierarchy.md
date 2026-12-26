# 页面层级与导航

## 受管页面的层级

Draft 根据页面所在的文件位置组织受管 Wiki 的层级。一个主题可以只有一篇页面，也可以拥有若干子页面。例如：

```text
Wiki/
├── index.md
└── pages/
    ├── overview.md
    └── research/
        ├── index.md
        ├── background.md
        └── results/
            ├── index.md
            └── experiment.md
```

在这个 Wiki 中，首页是最上层的页面；研究主题的首页 `pages/research/index.md` 管理研究背景和研究结果这两个主题，而研究结果又管理实验记录。

Draft 将受管页面分为三种类型：

| 页面类型 | 文件位置 | 规则 |
| --- | --- | --- |
| 首页 | 根目录的 `index.md` | Wiki 唯一的首页，没有上级页面。即使没有子页面，也保留一个空的“子主题”小节。 |
| 叶页面 | `pages/` 下除各级主题首页外的 Markdown 文件，例如 `pages/overview.md` | 没有子页面，也没有“子主题”小节。 |
| 枢纽页面 | `pages/` 下某个主题目录的 `index.md`，例如 `pages/research/index.md` | 用于组织该主题的直接子页面，拥有一个“子主题”小节。普通枢纽页面没有子页面时，需要转换为叶页面。 |

`pages/index.md` 是保留路径，不能用来存放另一个 Wiki 首页。同一个主题也不得同时存在叶页面与对应的枢纽页面，例如同时用 `pages/research.md` 和 `pages/research/index.md` 表示同一个研究主题。

除 Wiki 首页和 Draft 已生成的结论汇总文件外，受管页面都位于 `pages/` 内。其他位置的 Markdown 文件不属于受管页面。候选 Wiki 中可以通过符合要求的移页操作将这些文件纳入管理；已登记 Wiki 不接受这种纳管方式。

## 上级页面和导航

除 Wiki 首页外，每个受管页面都具有一个上级页面。上级页面由文件在目录中的位置决定，并记录在页面头部的 `parent` 字段中。

以上图为例：

| 页面 | 上级页面 |
| --- | --- |
| `pages/overview.md` | `index.md` |
| `pages/research/index.md` | `index.md` |
| `pages/research/background.md` | `pages/research/index.md` |
| `pages/research/results/index.md` | `pages/research/index.md` |
| `pages/research/results/experiment.md` | `pages/research/results/index.md` |

上级页面的正文中有一个名为“子主题”的二级标题，其下的列表用于导航到每一个直接子页面。假设研究背景和研究结果的页面标题分别为“研究背景”和“研究结果”，研究主题首页的导航为：

```markdown
## 子主题

- [研究背景](background.md)
- [研究结果](results/index.md)
```

只有这个小节中的规范列表项表示父子导航；正文其他位置的链接只是普通引用。列表项采用 `- [标题](相对目标)` 的格式，并满足以下要求：

- 每个直接子页面恰好出现一次，不列出间接后代或其他主题的页面。
- 每项只包含一个 Markdown 链接，不包含图片、附加文字、悬停提示、嵌套列表或链接片段。链接目标相对于当前页面所在的目录，必须指向对应的直接子页面。
- 链接文字与该子页面的一级标题所表示的文字一致，不能使用别名。
- 小节中除了空行及上述列表项之外，不包含其他内容，也不允许多个同名小节。
- 列表项的声明顺序就是子页面的导航顺序。无关的编辑不改变导航顺序；结构操作只调整本次操作确实涉及的条目。

如果 Wiki 已生成结论汇总，首页在所有直接子页面之后还须保留一个固定的链接 `- [结论汇总](conclusions.md)`，作为“子主题”小节的最后一个非空列表项。它不计入首页的直接子页面集合；未生成结论汇总时，不应出现这个列表项。

页面所在的目录、页面头部记录的上级页面和上级页面中的导航必须一致。Draft 不通过标题相似或文件同名来猜测父子关系。用户用其他工具移动了文件，如果这些信息因此不一致，Draft 报告问题，而不是凭移动后的文件位置偷偷修补导航。

## 将叶页面转换为枢纽页面

假设研究主题最初只是一篇页面，后来需要将同一层级的研究背景和实验记录组织到该主题下。转换前的目录如下：

```text
pages/
├── research.md
├── background.md
├── experiment/
│   ├── index.md
│   └── record.md
└── overview.md
```

调用方选择 `pages/research.md` 作为将要转换为枢纽的叶页面，并指定要纳入其中的 `background.md` 和实验记录枢纽页面。这项操作称为枢纽升格。完成后的目录如下：

```text
pages/
├── research/
│   ├── index.md
│   ├── background.md
│   └── experiment/
│       ├── index.md
│       └── record.md
└── overview.md
```

原来的研究页面变成同名目录的首页。被选中的同级页面成为它的直接子页面；其中的枢纽页面连同全部后代一起移动，保留原文件名和子目录层次。未被选中的概览页面仍在原位置。

Draft 将原来的研究主题导航链接指向新位置，在新枢纽页面中建立“子主题”列表，并按照被选中页面在原父导航中的相对顺序排列，不按调用方提供参数的顺序重新排序。移动的子页面头部信息随实际上级页面变化而更新。

升格要求目标确实是叶页面，被选中的页面均已纳入管理、互不重复，并且与目标叶页面拥有同一个上级页面。调用方至少需要选择一个同级页面。草率地把其他目录中的页面混入新主题，或者在目标目录存在冲突时吸收未选择的页面，均不允许。

## 将空枢纽页面转换为叶页面

当一个非首页的枢纽页面不再拥有子页面时，可以将它转换回叶页面，这项操作称为枢纽收拢。

例如，研究主题中的全部子页面已经移走：

```text
pages/
└── research/
    └── index.md
```

收拢后：

```text
pages/
└── research.md
```

Draft 将枢纽首页移动到上一级目录的同名 Markdown 文件，去除已不需要的“子主题”小节，并更新上级页面的导航。页面的其他内容仍然保留。

这里的“空”是指没有受管子页面，而不要求目录中没有任何其他文件。如果 research 目录中还存有图片、附件或其他不移动的文件，Draft 保留它们及该目录；只有能够确认目录归本次操作处理且确实已经没有任何内容时，才删除目录。

Wiki 首页不能收拢，已经是叶页面或仍拥有受管子页面的枢纽页面也不满足收拢条件。

收拢可以由调用方主动发起。在移页或枢纽升格导致某个非首页枢纽页面变空时，Draft 自动把必要的收拢并入同一次操作。如果一次收拢又使另一个上级枢纽变空，则继续处理，直至没有由本次操作产生的可确认空枢纽页面。自动收拢不产生独立的操作结果。

## 层级变更的检查和提交

升格和收拢均支持预演。在确认请求有效、Wiki 能够正常写入且不存在需要恢复的操作后，Draft 按下表的先后顺序检查相关文件。如果某一步失败，就报告该步骤发现的错误，不继续用后续步骤的问题替代它。

| 检查顺序 | 枢纽升格 | 枢纽收拢 |
| --- | --- | --- |
| 1. 文件是否存在 | 检查要升格的页面、所有选中的同级页面及必要的上级页面。 | 检查要收拢的页面及必要的上级页面。 |
| 2. 页面是否受管 | 相关页面必须属于受管 Wiki 的页面结构。 | 相关页面必须属于受管 Wiki 的页面结构。 |
| 3. 当前内容是否符合规则 | 检查相关页面的标题、头部信息和导航等。 | 检查相关页面的内容和导航。目标为空的非首页枢纽是收拢操作要处理的情况，不在此步拒绝。 |
| 4. 是否符合操作条件 | 先检查目标是否为叶页面，再检查被选中的页面是否都与它同级。 | 先拒绝首页或叶页面，再检查是否仍有受管子页面。 |
| 5. 是否能够确定所有改动 | 必须确认选中子树的新路径、上级页面、导航以及需要更新的链接。 | 必须确认收拢后的新路径、上级页面、导航、链接和目录的保留或删除条件。 |
| 6. 新位置是否冲突 | 新路径已被其他文件或目录占用，或将意外吸收未选中的页面时，拒绝操作。 | 目标 Markdown 路径已被占用，或与须保留的内容冲突时，拒绝操作。 |
| 7. 完成后的 Wiki 是否符合要求 | 已登记 Wiki 必须完成无过滤的完整检查，且不存在错误。警告不阻止操作；候选 Wiki 中与本次操作无关的已有错误也不阻止操作。 | 同左。 |

在同一步检查涉及多个文件时，先检查主要目标，再按规范根相对路径顺序检查所选同级页面及第一次需要读取的上级页面；不受调用方参数的排列影响。例如，要升格的页面本身已经是枢纽页面，同时选中的另一个页面不存在，应先报告文件不存在。自动收拢沿用触发操作已经取得的文件信息和相同的错误判断规则，无法确认其候选、顺序或最终状态时拒绝整个触发操作。

Draft 先确定所有移动文件原来的路径和移动后的路径，再根据这些对应关系修改页面头部、导航和需要更新的链接。已存在的结论汇总中涉及被移动页面的链接目标也随之更新，但结论成员及其含义不发生变化。

预演只检查这些改动能否完成，不写入文件。实际执行时，Draft 将文件移动、上级页面信息、导航、链接改写以及必要的自动收拢作为一次完整操作处理。不能确认全部改动时，拒绝执行；如果保存过程中发生中断或结果无法确认，不报告部分成功，保留可用于恢复的记录。恢复之后如需重试，应重新核对当前文件、同级关系、导航及实际需要的路径变更。

## 层级变更错误选择

升格和收拢通过公共请求及准入检查后，按表从上到下选择第一项成立的事实；无序页面集合按规范路径处理。自动收拢与触发它的移页或升格共用一次操作及其错误结果。

### 升格

| 阶段与前置事实 | 唯一结果（零写） | 反例：即使后续事实也成立，仍只命中本行 |
| --- | --- | --- |
| 1. 必需路径：`page`、按规范路径排序的每个 `sibling`，或认证它们所需的既有 parent 路径不存在 | 选择 `operation.path_not_found`；同一无序集合按规范路径选择第一个缺失路径，零写 | `page` 已存在但已经认证为 hub，同时最小 sibling 路径不存在；不选择 `promote.candidate_not_leaf` |
| 2. 管理状态：路径已存在，但命令要求受管理的 `page`、sibling 或必需 parent 未纳管 | 选择 `operation.path_not_managed`；candidate 和 registered 都只接受受管理的 promote 操作数，零写 | `page` 与其余 sibling 都存在且已纳管，但规范顺序第一的 sibling 存在且未纳管、其 after-path 还会碰撞；只选择 `operation.path_not_managed` |
| 3. 直接内容认证：已读取的页面、parent 或导航明确违反规则 | 复用同一事实的 Check code；零写，不新增 `operation.content_invalid` | `page.frontmatter_invalid` 已认证，而链接闭包暂时不可取得；只选择 `page.frontmatter_invalid`，不选择 `runtime.closure_incomplete` |
| 4. 命令资格：先检查 `page` 是否为叶；若不是，选择 `promote.candidate_not_leaf`。仅当它是叶时，才按 sibling 规范路径顺序检查共同 parent；首个不匹配选择 `promote.parent_mismatch` | 资格错误零写；不因 operand 输入排列改变选择顺序 | `page` 已认证为 hub，且新 hub 的一个目标路径已被占用；只选择 `promote.candidate_not_leaf`，不选择 `operation.path_conflict` |
| 5. 计划事实：形成保名 mapping、parent/导航、链接或 after-state 所需事实在首次需要时无法完整稳定取得 | 选择 `runtime.closure_incomplete`；零写，mapping 不新增未知范围 | registered after-state 预计会有 Check error，但链接闭包无法稳定取得；只选择 `runtime.closure_incomplete`，不运行最终 Check |
| 6. 碰撞或已认证的最终路径状态：未选择页面将被吸收、目标路径或 mapping after-path 被其他对象占用 | 选择 `operation.path_conflict`；零写 | mapping 已完整，某 after-path 被占用且 registered after-state 另有导航 error；只选择 `operation.path_conflict`，不提前选择 `operation.check_failed` |
| 7. registered 完整 after-state Check：此前计划、mapping 和碰撞均已通过，且无过滤完整 Check 仍有 error | 选择 `operation.check_failed`；warning 不阻止，candidate 不因闭包外既有 error 阻止，零写 | registered mapping 已形成、无碰撞，完整 after-state Check 只认证出一个 `navigation.invalid`；只选择 `operation.check_failed` |

### 收拢

| 阶段与前置事实 | 唯一结果（零写） | 反例：即使后续事实也成立，仍只命中本行 |
| --- | --- | --- |
| 1. 必需路径：`hub`，以及形成既有 parent/导航事实首次需要的必需路径不存在 | 选择 `operation.path_not_found`；按规范路径选择第一个缺失路径，零写；未取得的角色或碰撞事实不参与选择 | `hub` 已认证为 hub 且仍有受管理子页面，但其必需 parent 路径缺失；不选择 `collapse.hub_not_empty` |
| 2. 管理状态：路径已存在，但命令要求受管理的 `hub` 或必需 parent 未纳管 | 选择 `operation.path_not_managed`；零写 | `hub` 已存在但未纳管，同时其 collapse after-path 已被占用；只选择 `operation.path_not_managed` |
| 3. 直接内容认证：已读取的目标、parent 或导航明确违反规则 | 复用同一事实的 Check code；零写；目标自身 `page.role_invalid`/`empty_non_root_hub` 是本操作要修复的合法 before-state，不在此阶段拒绝 | 目标导航已认证为 `navigation.invalid`，而链接闭包无法取得；只选择 `navigation.invalid`，不选择 `runtime.closure_incomplete` |
| 4. 命令资格：先拒绝根或非 hub：`collapse.target_not_collapsible`；root/not_hub 的事实分区按 [公共结果与错误规则命令特有领域 code 登记](../operations/results.md#错误码)投影。仅当目标是非根 hub 时，才拒绝仍有受管理子页面的 `collapse.hub_not_empty` | 资格错误零写；非 Markdown、附件和其他 retained 节点不计为受管理子页面 | 目标是根页面且 after-path 已被占用；只选择 `collapse.target_not_collapsible`，不选择 `operation.path_conflict` |
| 5. 计划事实：形成 hub-to-leaf mapping、parent/导航、链接、目录物理状态或 after-state 所需事实在首次需要时无法完整稳定取得 | 选择 `runtime.closure_incomplete`；零写。自动子阶段的 after-tree、候选集合或顺序不可认证时，整个触发操作同样选择此错误 | after-tree 候选集合不可认证，且若完整 after-state Check 可运行会有 `navigation.invalid`；只选择 `runtime.closure_incomplete`，不运行最终 Check |
| 6. 碰撞或已认证的最终路径状态：collapse 派生 after-path 被其他对象或 retained 路径占用 | 选择 `operation.path_conflict`；零写 | 目标是可证明为空的非根 hub，`hub.md` 已被占用且 registered after-state 另有 error；只选择 `operation.path_conflict`，不选择 `operation.check_failed` |
| 7. registered 完整 after-state Check：此前 mapping、目录边界和碰撞均已通过，且无过滤完整 Check 仍有 error | 选择 `operation.check_failed`；warning 不阻止，candidate 不因闭包外既有 error 阻止，零写 | registered 的空非根 hub 已完成 collapse mapping 且无碰撞，完整 after-state Check 认证出一个 `page.parent_invalid`；只选择 `operation.check_failed` |


## 验收场景

- 验证首页、叶页面、枢纽页面、保留路径及同一主题的双重表示；首页没有子页面时仍保留“子主题”小节。
- 分别构造缺失或重复的导航、无效链接、标题不匹配、子页面遗漏或重复，以及正文其他位置的同目标链接。确认只有规范的导航列表表示父子关系，并保持未受影响的导航顺序。
- 升格时同时选择叶页面和具有后代的枢纽页面，检查新目录保留名称、子树层级及原同级顺序，未选择的页面原位不变。对于跨父、重复选择、目标不是叶页面以及新路径冲突的请求，确认拒绝。
- 收拢没有子页面的普通枢纽，检查其首页变为同名叶页面，修改上级导航并保持入站、出站链接的目标。对于首页、叶页面或仍拥有受管子页面的枢纽，确认拒绝；目录仍有附件或无法确认为空时不能删除。
- 构造移页后连续产生空枢纽的情况，确认必要的自动收拢属于同一次操作，不能拆分成多个成功结果。
- 在多项错误同时存在时，确认按检查顺序报告最早的问题；全部检查通过后才能提交。预演不写入，保存中断时不报告部分成功。
