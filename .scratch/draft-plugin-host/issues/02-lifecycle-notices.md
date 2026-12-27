# 验证六类变更通知与插件启停

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 让管理动作和每种核心通知经真实入口正确工作。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [插件事件](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/events.md) · [自动维护](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/maintenance.md) · [使用管理规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/management.md) · [安装与卸载规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/installation.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design/dispatch.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-human
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/operations/execution.md
  - plugins/draft/docs/spec/operations/maintenance.md
  - plugins/draft/docs/spec/trash/retention.md
  - plugins/draft/docs/spec/operations/results.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

[首个计数器](01-installed-counter.md)已在 `c3461b003b11be70d0c1fb00f7b4cac1973126b3` 验证，六类通知已在 `24fe883756d3f82b76917638b1c468da89217dae` 验证，维护补办已在 `396d7e2dc946f42fe053c0dab8fd358409484631` 验证。继续在已登记隔离根实施普通设置读取；普通 Markdown、候选根、稳定 ABI 和缓存接口保持原有待决边界。

## 文件

- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/confirmed_changes.py`、`operations.py`、`trash.py`：保存事务已经核验的变更依据，普通操作确认后归集，恢复在关联清理及释放锁后归集。
- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/package.py`、`cli.py`、`runner.py`：接受六类订阅，按操作归集，在交付上下文时重验权限；复用 `service.py` 的现有调度与过滤。
- 接入 `plugins/draft/skills/draft/scripts/runtime/src/draft/cli.py` 的确认结果与维护机会；用 `plugins/draft/skills/draft/scripts/runtime/src/draft/operation_facts.py`、`plugins/draft/skills/draft/scripts/runtime/src/draft/write_outcome.py` 的现有事实，不从文件恰好可见推导成功。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_lifecycle.py` 和 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_notices.py`。
- 维护接线修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/service.py`、`registry.py`、`host.py` 与 CLI；新增 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_maintenance.py`，并扩展安装包验收。

## 接口与调用约定

核心收集器保存 `ConfirmedWrite`，包含操作标识、计划及已校验的写前内容；只有普通操作的 `completed`、回收的 `trash_retained`，或恢复完成关联清理后的成功结果才进入集合。宿主在锁释放后从这些依据形成六类定位通知，按操作交给 `dispatch_notices`；不重新读取当前文件来判断是否已确认。解析或插件错误单独报告，不改变核心结果。维护机会是独立入口，不构造虚假的写入。相同 Wiki、相同插件只运行一份。

实验通知继续使用 `operation_id`、`kind`、`path` 三个字段。移动为原位置与新位置各生成定位通知，按各自路径的读权限过滤；不借通知披露未获准路径，也不以该编码冻结正式移动协议。一次操作里同一类型与路径去重，订阅多类的插件收到一个合并集合。回收/恢复造成的枢纽升降级由领域计划提供移动事实；内部回收包路径不成为页面通知。

维护补办复用 `service.py`、`registry.py` 的本机登记、运行锁和回执。每个 Wiki / 插件只保存一个待办代次，不保存供重放的通知。匹配确认通知时先登记新的待办代次，再尝试运行。已保存的成功回执确认对应代次已完成；查询时只选择没有成功回执的代次。该回执不能结案后来登记的代次。忙碌、失败、超时和未确认保留待办；旧运行完成不能清除后来触发的代次。停用或授权失效时不启动 Wasm，卸载撤销该安装的待办但保留动作与恢复证据。

| 当前入口 | 维护行为 |
| --- | --- |
| `query page/links/backlinks/relations/status/recoverable` 成功 | 只尝试当前 Wiki 已有待办；空通知调用原登记的处理命令，重新读取现状。 |
| `create/status/relation/move/promote/collapse/trash/restore` 确认写入成功 | 先投递当前通知；同次命令未尝试的待办插件可补办，每个插件至多尝试一次。 |
| 内置 `generate-conclusions` 确认写入成功 | 只提供维护机会，不将派生生成另行编码为页面通知。 |
| 查询或写入失败、预演、无实际写入、Check、发现、帮助、回执、recover、外部变更 notify | 不启动插件维护，不清除待办。 |
| 插件有未确认单项效果 | 保留现场并报告需查证/恢复；维护不把未知效果当作可重做。 |

补办仍使用新的调用标识和当前授权。派生页若内容相同，仅在现有发布回执、归属、核心完成日志及当前来源均可核验时复用已确认效果；保留原操作标识并报告未重写。文件内容相同本身不证明发布成功。该只读核对不改变核心写入确认与恢复规则。

### 普通内容设置的实验接线

设置文件由 Agent 明确准备在 Wiki 内，通过 `grant --settings <相对 JSON 路径>` 给单个插件绑定读取权限。宿主只读该文件，不接管既有目录，不创建或修改 Wiki 设置，不从命令参数、安装记录或环境导出配置。绑定与其他授权一样只在本机保存。

清单的可选 `runtime.wiki_settings` 声明字段及 `wiki-path` / `page-path` 类型，使用者同时声明 `settings.read`。实验文件只含 `version: 1`、完整 `plugin_id` 和 `values`；字段须与声明完全一致，值只允许 Wiki 内的规范相对路径，`page-path` 还要求 `.md`。此增量验证主题范围和生成页位置；其他普通设置类型及默认存放位置留待接口评审。安装、启用、授权、本机路径和密钥没有对应的设置类型或导出路径。

Wasm 用 `setting(name_ptr, name_len, out_ptr, capacity)` 读取自身字段；它不能选择文件或其他插件身份。每次读取按本次命令的授权判断绑定。已读取的 Wiki 设置仍加入发布的来源核验；设置内容改变时不得使用旧依据发布，授权配置的新绑定由下一次命令读取。设置中的页面位置不授予页面读取、发布或接管权限。

| 状态 | 结果 |
| --- | --- |
| 只复制 Wiki，未安装、未启用或未授权 | 不启动 Wasm；设置文件不成为本机安装或授权。 |
| 授权文件有效且身份、字段和路径符合声明 | 只向已授权的该插件交付字段值。 |
| 文件缺失、非普通文件、符号链接、身份不符、非法或未知字段 | 明确拒绝；不把它解释为空设置，不回显文件中的值。 |
| 运行中撤销、停用或重绑设置 | 已启动命令保持原授权和绑定；发布仍会核对实际来源是否改变。下一条命令读取新配置，撤权后不得启动。 |
| 停用再启用 | 沿用仍有效的本机绑定；撤销不会被启用恢复。 |
| 卸载、复制后重新安装 | 保留设置文件、派生页和回执；设置绑定须重新授权。 |

实现文件：新增 `plugin_host/settings.py` 负责受限文件与内容校验；修改 `contracts.py`、`package.py`、`registry.py`、`host.py`、`runner.py` 和插件 CLI，复用标准库 JSON、现有 no-follow 读取和来源观察。测试新增 `test_plugin_settings.py` 和独立参考 Wasm，验证双根复制、当前权限、来源变化及卸载保留，并从 wheel 验证同一入口。

缓存清理的正向路径仍缺独立依据：当前宿主没有生成插件持久缓存，也没有登记缓存的生产者、重建来源和恢复依赖。不能把任意名为 cache 的文件或现有 `.draft` 内容认定为插件缓存。先验证卸载保留这些未知文件、设置与恢复记录；通用缓存接口及清理失败后的恢复语义不由此增量确定。

后续设计需明确由哪个入口建立缓存归属、哪些来源足以证明可重建，以及卸载撤销授权后清理中断怎样查证和继续。现有 `.draft` 顶层成员由核心 `checker.py` 核验，未登记成员会产生 `internal.unexpected_entry`；不能直接把该目录交给插件，也不能把核心索引和恢复资料当作该插件的缓存清理。

### 主机编译缓存的清理验收

仅缓存 Wasmtime 从已经核验的签名模块生成的本机编译文件，不提供插件任意文件缓存权限。运行时按 Wiki 和插件完整 ID 独立保存缓存及创建证据；缓存消失或不可信时重新编译，不从它推导插件授权。已有文件与记录不匹配或含来源未记明的文件时不将其交给编译器加载。显式发现与回执不创建缓存。

正常卸载完成数据库事务后，再核对同 Wiki/插件运行锁。不递归删除整个目录；逐个清理能与记录核对路径和摘要、已能从签名包重建的本机文件。未知或已变化的文件、插件设置、派生页和历史回执保留。如果原调用还持有运行锁，卸载仍撤销本机授权，保留缓存并报告清理未完成，不非法抢占该调用。

用 `test_plugin_compile_cache.py` 在隔离安装包环境从一次真实 Wasm 调用产生缓存，然后以 CLI 卸载。另放一个无记录的文件并改动一个已登记的缓存，验证保留这两项，另一个可核实的编译文件被删除，派生页与回执不变；重新安装必须重新授权，且无缓存时可运行。

## 步骤与验收

正式清单中的[事件处理器](../../../plugins/draft/docs/proposals/plugin-host-interface/design/interfaces/manifest.md#事件)与公开命令独立；旧清单的 `runtime.notification`、`runtime.wiki_settings` 只用于历史候选复验。任务12验证不公开命令的事件处理、内部入口分发及正式清单字段。

- [ ] 隔离样本中暂停一条已获授权的调用，再保存同一 Wiki 的缩权配置。原调用仍按原范围执行，但不能获得新增授权；后续新命令使用新配置。模拟配置保存中断，验证新命令不会拿到半份配置，也不会从 Wiki 内容或插件清单扩大授权。

- [x] 参数化测试页面新增、更新、移动、回收、恢复和链接变更；复合写入给同一插件一次，只交给它订阅且获准的通知。查询、无变化、预演、未确认不发页面变更通知。
- [x] 覆盖确认后释放核心写锁再启动插件；忙碌和超时后下次按现状补办。插件结果缺失不覆盖正文成功；禁止正文失败触发假成功。
  查询与确认写入已接通维护机会，使用新的调用标识与空通知按现状计算。未知单项效果保留并阻断自动补办，须另行查证和恢复。
- [ ] 用两个隔离根验证设置可复制、本机启用和授权不复制；停用后显式重启沿用仍有效的授权，卸载后重装必须重授。卸载只清明示归属且可重建的缓存；验证设置、派生页、回执不变。
  已验证普通路径设置随 Wiki 复制，目的机器需要重新安装、启用并授权读取；停用/重启保留有效绑定，撤销或卸载后须重新授权。卸载后设置、派生页、未知归属文件、只读回执与可恢复记录保留。卸载只撤销本机安装、授权和待办；可重建缓存的生产与登记接口尚未交付，正向清理保持待决。
- [ ] 实现登记、调度及超时结果，分别执行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_lifecycle.py -q` 和 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_notices.py -q`。记录测试所用根和真实终端入口，提交。
  六类通知、维护补办和普通路径设置已通过真实入口；该项仍等待缓存正向清理及其恢复规则的组合验收。

## Comments

2026-12-17，从远端确认的 `c3461b003b11be70d0c1fb00f7b4cac1973126b3` 继续实施。范围是 Linux x86_64 / Python 3.12.14 上的已登记隔离根；实验开关、现有写入确认、授权和回执规则继续保留。

确认通知从事务已经校验的内容形成，宿主不凭重新读到的文件判断完成。回收完成耐久 `trash_retained` 后才收集；恢复执行器即使已经写回页面，也要等待关联清理与释放锁。测试在页面可见后的日志写入、恢复包清理阶段分别制造失败，证明不会通知插件。通知上下文交给 Wasm 前重新核对当前读权限，权限收窄时拒绝交付，核心已确认结果保持成功。

参考计数器订阅六类通知。独立 `notices.wat` 通过实验 `context` 接口取得通知，再经真实发布写入派生页；测试从该页核对类型、路径、操作和调用标识。移动的多类通知只启动一次插件，未订阅或未授权的路径不出现，无匹配时不加载 Wasmtime。回收最后一个子页造成的枢纽降级、恢复引起的升格，按页面移动处理，不误报成父页回收或恢复。

从实际 wheel 冷安装后，计数器在创建、移动、回收、恢复入口完成计数变化。恢复仍遵守原有父导航冲突规则；插件首次新建派生页导致父导航改变时不能绕过该规则。隔离的往返样本先生成目标页，再验证后续更新。

验证环境使用 Wasmtime 51.0.0。核心 `tests/unit` 为 1,036 项及 2 个子测试通过；核心 `tests/integration -m 'not network'` 为 1,459 项通过、9 项网络测试排除。上述集成回归包含六类通知 21 项、生命周期 2 项，以及扩展后的计数器往返测试。另行执行 `test_plugin_distribution.py -m network`，从 wheel 冷安装的真实终端验收 1 项通过；未重复运行其余未受影响的网络或适配层测试。所有 Wiki 与本机状态都由测试临时目录隔离。

变更文件的 Ruff 检查通过，新增文件及其他已格式化文件的格式检查通过。完整核心检查仍有基线已存在的 4 项 Ruff、9 个文件格式差异、7 项 Pyright 诊断，未新增诊断；本次测试通过不代表完整发布门禁已通过。

2026-12-17，从远端确认的 `24fe883756d3f82b76917638b1c468da89217dae` 继续实施维护补办，沿用 Linux x86_64 / Python 3.12.14 / Wasmtime 51.0.0。真实 CLI 并发证明：同 Wiki 忙碌时核心保存继续成功，旧调用完成不消费新代次，另一 Wiki 的同一插件独立运行。六类既有查询都能提供补办机会；确认写入可以补办没有匹配当前通知的待办插件。查询结果先由核心形成，插件结果独立报告，不宣称普通查询提供“最新汇总”读取接口。

真实 Wasm 分别在发布前和发布后无限计算，由测试缩短的时间预算触发 `plugin.timeout`。下次合格入口重新计算当前内容；已确认的同内容发布保留原操作标识并报告 `unchanged`，未重复改写文件。缺失调用总回执时仍能核对单项发布；旧调用回执保持原样。未知单项效果返回 `plugin.recovery_required`，不运行 Wasm、不重新发布或自动恢复。

恢复回归增加公共错误断言 `trash.restore_conflict`，并通过 `query recoverable` 确认原回收记录仍可恢复。先创建派生页的顺序仅约束计数器样本，父导航核验仍按现行恢复合同执行。

维护增量的最终验证：核心单元测试 1,036 项及 2 个子测试通过，核心非网络集成测试 1,480 项通过、9 项网络测试排除。其中新增维护测试 21 项，覆盖跨进程忙碌、两个隔离根、六类查询、确认写入、真实 Wasm 超时、当前权限、回执故障、来源冲突、卸载和早期本机登记兼容。冷安装 wheel 的独立网络验收 1 项通过，新增授权补齐后的查询补办。新增与修改文件的 Ruff / 格式检查通过；完整静态检查仍保留既有的 4 项 Ruff、9 个文件格式差异和 7 项 Pyright 诊断。其余网络、适配层及其他平台未在本次重复验证。

2026-12-17，远端和本地基线均为 `396d7e2dc946f42fe053c0dab8fd358409484631`，工作区干净。按蓝度继续实施任务 02 的授权，交付普通设置的明确绑定与读取路径；行为依据为目标规格“使用者与能力边界”和“首版插件可调用的接口”。设置不写入 Draft 私有目录，卸载缓存的正向清理保留上述具体缺口。

真实 CLI 和独立 Wasm 在两份 Wiki、两份本机登记中验证主题范围和输出页位置。复制只带走内容设置；目的机器未安装、未启用或缺设置读取授权时，不加载 Wasmtime。设置路径不扩张页面权限，文件与身份须符合清单；设置变化、撤销或重绑在读取和发布时重新核验。无效设置造成的插件失败不改变核心保存，修复后可由已批准查询按现状补办。

卸载前后逐文件核对隔离 Wiki，设置、派生页、未知缓存名称和核心回收证据保持相同；只读回执保留原结果，`query recoverable` 仍列出原回收操作。重装须重新授权设置。尚未实现持久缓存的生产、登记和正向清理，因此这部分验收项不勾选。

设置增量在 Linux x86_64 / Python 3.12.14 / Wasmtime 51.0.0 验证：核心单元测试 1,036 项及 2 个子测试通过；核心非网络集成测试 1,522 项通过、9 项网络测试排除。设置专项 42 项通过，包括两份本机状态、异常文件类型、64 KiB 边界、权限与来源变化、卸载保留、维护补办和早期登记只读兼容。冷安装 wheel 的真实终端验收 1 项通过，覆盖复制设置后的两根独立授权与发布。变更文件的 Ruff、格式与 Pyright 检查通过；完整静态检查仍有既有的 4 项 Ruff、9 个文件格式差异和 7 项 Pyright 诊断。适配层、其余网络测试及其他平台未在本次重复验证。

本任务的通知、维护和普通路径设置可以单独评审。其他普通设置类型、默认存放位置、可重建缓存、插件回执与恢复接线，以及正式 CLI / ABI 和根范围决策仍待后续工作。清单中的通知参数仍随本机安装包保存；普通设置通过独立文件绑定读取，不与命令参数隐式合并。显式 `recover` 收敛旧操作时不伪造新页面通知，也不重放已确认的插件效果。

2026-12-18：在显式启用的隔离 YAML Wiki 上，用 Linux 安装包和签名只读订阅者验收六类核心通知。Draft 用命令选定的 Wiki 登记解释本次事务校验过的页面字节，正文链接与索引使用同一解析规则。移页可以同时更新反链来源，而 YAML 页头里的链接形备注不算正文链接。回收最后一个子页及恢复时，枢纽降格、升格仍是移动，不冒充回收或恢复。状态不变、预演、Check 和失败操作不投递；已确认的写入错过调度时，下次成功查询按现状补办一次。允许写入的 YAML 订阅插件和正向缓存清理不在这次验收范围内。
