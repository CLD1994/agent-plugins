# 交付与公开入口

## 交付身份

插件、Skill（供 Agent 使用的技能说明）、命令和插件市场登记使用同一个公开名称 `draft`。所有发布产物的名称、入口路径和登记信息必须一致；不以旧身份识别、迁移、升级或双读。发布前检查清单、Skill、命令帮助与实际安装后的调用，发现不一致即停止发布。

Draft 的核心实现页面及 Wiki 行为，宿主适配层负责将命令、宿主环境及通知交给核心，并返回核心结果。核心不能依赖宿主适配层；适配层不能自行定义另一套行为、重试、恢复或错误规则。桥接、绑定与会话开始通知只提供宿主运行所需的事实。无法确认入口、绑定或结果时报告错误，不将失败转为成功。

## 根目录和初始化入口

`draft init ROOT [--candidate]` 显式指定目标目录；有 `--candidate` 则创建候选 Wiki，否则创建已登记 Wiki。不支持预演，也不通过工作目录或环境变量另选根。

其他受管命令按 `--root`、`DRAFT_ROOT`、物理工作目录的祖先顺序选择根目录。环境变量必须为绝对路径；显式参数接受绝对及相对路径，相对路径以物理工作目录为准，现有符号链接按照平台规则解析为唯一绝对路径。最高优先级候选无效不回退。仅含旧登记文件或旧内部目录的祖先跳过；显式指定这类目录返回 `runtime.root_invalid`，reason 为 `not_draft_root`。

## 普通 Wiki 命令

所有普通 Wiki 命令均显式指定根目录；路径参数使用实际根相对文件名，不用 URL 编码。

```text
draft wiki read ROOT NOTE [--json]
draft wiki search ROOT TEXT [--note NOTE] [--json]
draft wiki check ROOT [--anchors] [--json]
draft wiki backlinks ROOT NOTE [--json]
draft wiki reachability ROOT ENTRY [ENTRY ...] [--json]
draft wiki create ROOT NOTE --from-file FILE [--json]
draft wiki update ROOT NOTE --from-file FILE --expect-sha256 SHA [--json]
draft wiki append ROOT NOTE --from-file FILE --expect-sha256 SHA [--json]
draft wiki move-plan ROOT SOURCE DESTINATION [--json]
draft wiki move ROOT SOURCE DESTINATION [--json]
draft wiki move-recover ROOT [--json]
```

## 受管 Wiki 公共输入约定

公开请求字段为封闭对象，按操作类型检查。命令入口和其他集成调用采用相同的领域输入条件；根选择、输出格式和执行模式不属于领域请求成员。调用方不提供路径映射、当前关系、导航、检查结果或内部计划。

`RootPath` 表示规范 Wiki 根相对路径，使用 POSIX 风格的斜杠分隔；绝对路径、`./`、重复分隔符、点段、反斜线、NUL 和控制字符均不合法。大小写、Unicode 和普通空格原样比较，不裁剪、不作 URL 解析或百分号解码。`?`、`#`、`%` 是字面字符。`OperationId` 与 `trash_id` 都使用 36 字符小写 UUID v4，不透明且不含路径、时间或排序意义。

## 受管 Wiki 操作输入

`OrdinaryRequest`（普通操作请求）以必需字段 `operation` 区分的封闭对象。所有字段均为 JSON 成员；
表中的“无”表示该成员不能出现。

| `operation` | 必需字段 | 可选字段 | 支持 mode |
| --- | --- | --- | --- |
| `create` | `page: RootPath`、`title: string`、`status: pending \| proposed` | 无 | `execute`、`dry_run` |
| `move` | `sources: RootPath[]`、`target: RootPath` | 无 | `execute`、`dry_run` |
| `promote` | `page: RootPath`、`siblings: RootPath[]` | 无 | `execute`、`dry_run` |
| `collapse` | `hub: RootPath` | 无 | `execute`、`dry_run` |
| `status_set` | `page: RootPath`、`status: pending \| proposed \| confirmed \| superseded \| closed` | `note_change` | `execute`、`dry_run` |
| `relation_add` | `source: RootPath`、`relation_type`、`target: RootPath` | 无 | `execute`、`dry_run` |
| `relation_remove` | `source: RootPath`、`relation_type`、`target: RootPath` | `target_status` | `execute`、`dry_run` |
| `generate_conclusions` | 无 | 无 | `execute`、`dry_run` |
| `adopt` | 无 | 无 | 仅 `execute` |

`sources` 与 `siblings` 都是非空无序选择集合；重复值拒绝。`relation_type` 只允许
`depends_on`、`supersedes`、`challenges`。`parent`、反向关系和路径 mapping 是Draft
推导的事实，不能作为 request 字段。

`move.target` 以字面 `.md` 后缀静态分类：以该后缀结尾的是精确单文件 `file` target，其他
值是 `prefix` target；调用方不得另传 `target_kind`。多个 `sources` 配 `file` target 使用
`runtime.request_invalid` 的 `incompatible_fields`，`details.field` 为 `target`，并在读取
Draft 当前事实前拒绝。单个 source 的实际节点类型及其领域资格由
[结构操作](pages/move.md)读取和判断。

在所有 `sources` 成员已通过 `RootPath` 词法校验和重复检查、且 target 已完成上述静态
`file | prefix` 分类后，运行时接口还使用规范化 request 字符串做跨字段 self-mapping
检查。它不读取 root、文件系统或领域事实，也不形成领域 mapping：

| target 类型 | 静态 after-root 公式 | self-mapping 判定 |
| --- | --- | --- |
| `file` | 唯一 source 的规范化 after path 等于 `target` | `target == source` |
| `prefix` | 每个 source 的规范化 after root 等于 `target / basename(source)` | 任一 after root 等于对应 source；目录成员在该 after root 下保留 source 下的相对后缀，因此同一判断同时覆盖文件、文件集合和目录来源。 |

任一 self-mapping 命中时返回既有 `runtime.request_invalid`，使用
`details.field: target`、`details.reason: incompatible_fields`；公共错误 envelope、退出码和
其他字段按[公共结果、错误与可观测性](operations/results.md)登记。它发生在
选择或读取 root、认证 source 实际类型、形成领域 mapping 或建立计划之前，保持零写。该检查与
多个 source 配 `file` target 的既有静态拒绝并列，二者都不改变请求校验顺序或零写边界。

`note_change` 只能是恰含 `action: "set"` 和 `text` 的对象，或恰含
`action: "clear"` 的对象；省略表示保留既有说明。`target_status` 只可出现在
`relation_remove` 且 `relation_type` 为 `supersedes`，值域为 `pending`、`proposed`、
`confirmed`、`closed`。调用方可以预先提供合法值；它是否因当前关系事实而必需、是否应用及
目标状态如何变化，由[页面状态与关系](pages/relations.md#添加与删除)定义。

对应 CLI 形式是：

```text
draft create PAGE --title TITLE --status pending|proposed [--dry-run]
draft move SOURCE... TARGET [--dry-run]
draft promote PAGE SIBLING... [--dry-run]
draft collapse HUB [--dry-run]
draft status set PAGE STATUS [--note TEXT | --clear-note] [--dry-run]
draft relation add SOURCE RELATION TARGET [--dry-run]
draft relation remove SOURCE RELATION TARGET [--target-status STATUS] [--dry-run]
draft generate-conclusions [--dry-run]
draft adopt
draft trash PAGE [--dry-run]
draft restore TRASH_ID
```

修改命令不接受 `--limit`、`--offset` 或 `--count-only`。单值位置或选项重复、未知参数、
多余位置参数，以及不支持 DryRun 的命令收到 `--dry-run`，都在进入领域计划前以
`runtime.request_invalid` 拒绝。

命令、枚举和长选项区分大小写，只接受本页列出的 lowercase 值；不提供短别名。带值长
选项接受 `--name value` 与 `--name=value`，二者重复仍拒绝；选项可在位置参数前后，`--`
终止选项解析，其后都按位置参数处理。`draft --help`、`draft COMMAND --help`、
`draft GROUP --help` 与根级 `draft --version` 退出 0，不选择 root 或读取仓库；除确定帮助
层级所需的命令/命令组外，它们不能与其他参数组合。帮助和版本文字仅供人类阅读。

## 回收、恢复、查询和通知输入

`TrashRequest` 恰为 `{page: RootPath}`，支持 `execute` 与 `dry_run`。`page` 如何选择受管理
页面子树、package 包含哪些成员以及哪些页面角色可回收，由
[Trash 与 Restore](trash/index.md)定义。

`RestoreRequest` 恰为 `{trash_id: OperationId}`，只支持执行。成功 Trash 的
`operation_id` 同时就是该回收包的 `trash_id`，成功结果不重复输出同值的 `trash_id`；
实际成功的 Restore 可以有自己的 `operation_id`。

`ReadRequest`（查询请求）以 `query` 区分的封闭对象：

| `query` | 领域字段 | 集合控制 |
| --- | --- | --- |
| `page` | `page: RootPath` | 不接受 `limit`、`cursor`、`count_only` |
| `links` | `source: RootPath` | `limit`、`cursor`、`count_only` |
| `backlinks` | `target: {kind: page \| local \| external, value: string}` | `limit`、`cursor`、`count_only` |
| `relations` | `page: RootPath`、`direction: incoming \| outgoing` | `limit`、`cursor`、`count_only` |
| `status` | `status: pending \| proposed \| confirmed \| superseded \| closed` | `limit`、`cursor`、`count_only` |
| `recoverable` | 无 | `limit`、`cursor`、`count_only` |
| `check` | 可选非空数组 `codes`、`severities`、`paths` | `limit`、`cursor`、`count_only` |

集合控制的类型固定为：`limit` 是整数，`cursor` 是不透明字符串，`count_only` 是布尔值。
`backlinks.target` 恰含 `kind` 与 `value`：`page` 和 `local` 的 `value` 使用 `RootPath`；
`external` 的 `value` 是保留原文的外部 URI 字符串；fragment 不参与目标身份。不接受
无法脱离来源文件唯一解释的根外本地路径。

Check 的 `codes`、`severities`、`paths` 出现时都是非空数组；`codes` 的每项是已登记的
Check code，`paths` 的每项是 `RootPath`，`severities` 的值域见上表后的规则。三种筛选都只做
精确匹配，不接受模糊或前缀筛选，也不提供 `all` 或 `offset`。

`cursor` 是唯一 continuation 字段。它绑定 root、query、规范化过滤条件、来源范围、
当前语义快照和 `items` 或 `blockers` 其中一个集合，不能被其他命令或另一集合使用。
集合查询的 `limit` 默认 100，范围为 1 至 1000；`count_only: true` 时不得带 `limit`
或 `cursor`，`count_only: false` 表示普通集合查询。Check 的 `severities` 只允许 `error`、
`warning`；重复筛选值规范化去重，
同维度取并集、不同维度同时满足。

`ExternalFilesChanged` 是零业务字段信号，即唯一合法值是 `{}`。调用方不得传路径、变更
类型、重命名映射、stdin 清单、cursor、mode 或 DryRun；runtime 必须自行扫描并认证当前
根事实。通知不会成为查询或 Check 正确性的前提。

`recover()` 没有 request、身份选择字段或 mode；它是唯一显式收敛已认证 pending 现场的
入口。普通操作、读、DryRun 和 notification 都不得隐式调用它。

## 验收场景

- 验证实际安装后各命令、帮助、版本、插件身份及宿主适配入口一致。
- 核对请求字段和值域、CLI 参数映射、根选择优先级、模式及请求错误选择；核对非 CLI 调用按同样约束使用公开请求。
- 验证无效请求、错误根选择、通知与恢复入口不会额外产生业务动作，错误按公共结果投影。
