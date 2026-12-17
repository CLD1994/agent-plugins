# 验证六类变更通知与插件启停

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 让管理动作和每种核心通知经真实入口正确工作。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-human
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/lifecycle-and-handoff.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

[首个计数器](01-installed-counter.md)已在 `c3461b003b11be70d0c1fb00f7b4cac1973126b3` 验证，六类通知已在 `24fe883756d3f82b76917638b1c468da89217dae` 验证。继续在已登记隔离根实施维护补办；普通 Markdown、候选根、稳定 ABI、普通设置编码和缓存接口保持原有待决边界。

## 文件

- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/confirmed_changes.py`、`operations.py`、`trash.py`：保存事务已经核验的变更依据，普通操作确认后归集，恢复在关联清理及释放锁后归集。
- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/package.py`、`cli.py`、`runner.py`：接受六类订阅，按操作归集，在交付上下文时重验权限；复用 `service.py` 的现有调度与过滤。
- 接入 `plugins/draft/skills/draft/scripts/runtime/src/draft/cli.py` 的确认结果与维护机会；用 `plugins/draft/skills/draft/scripts/runtime/src/draft/operation_facts.py`、`plugins/draft/skills/draft/scripts/runtime/src/draft/write_outcome.py` 的现有事实，不从文件恰好可见推导成功。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_lifecycle.py` 和 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_notices.py`。
- 维护接线修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/service.py`、`registry.py`、`host.py` 与 CLI；新增 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_maintenance.py`，并扩展安装包验收。

## 接口与调用约定

核心收集器保存 `ConfirmedWrite`，包含操作标识、计划及已校验的写前内容；只有普通操作的 `completed`、回收的 `trash_retained`，或恢复完成关联清理后的成功结果才进入集合。宿主在锁释放后从这些依据形成六类定位通知，按操作交给 `dispatch_notices`；不重新读取当前文件来判断是否已确认。解析或插件错误单独报告，不改变核心结果。维护机会是独立入口，不构造虚假的写入。相同 Wiki、相同插件只运行一份。

实验通知继续使用 `operation_id`、`kind`、`path` 三个字段。移动为原位置与新位置各生成定位通知，按各自路径的读权限过滤；不借通知披露未获准路径，也不以该编码冻结正式移动协议。一次操作里同一类型与路径去重，订阅多类的插件收到一个合并集合。回收/恢复造成的枢纽升降级由领域计划提供移动事实；内部回收包路径不成为页面通知。

维护补办复用 `service.py`、`registry.py` 的本机登记、运行锁和回执。每个 Wiki / 插件只保存一个待办代次，不保存供重放的通知。匹配确认通知时先推进代次，再尝试运行；只有运行和回执均确认成功，且代次仍相同，才清掉待办。忙碌、失败、超时和未确认保留待办；旧运行完成不能清除后来触发的代次。停用或授权失效时不启动 Wasm，卸载撤销该安装的待办但保留动作与恢复证据。

| 当前入口 | 维护行为 |
| --- | --- |
| `query page/links/backlinks/relations/status/recoverable` 成功 | 只尝试当前 Wiki 已有待办；空通知调用原登记的处理命令，重新读取现状。 |
| `create/status/relation/move/promote/collapse/trash/restore` 确认写入成功 | 先投递当前通知；同次命令未尝试的待办插件可补办，每个插件至多尝试一次。 |
| 内置 `generate-conclusions` 确认写入成功 | 只提供维护机会，不将派生生成另行编码为页面通知。 |
| 查询或写入失败、预演、无实际写入、Check、发现、帮助、回执、recover、外部变更 notify | 不启动插件维护，不清除待办。 |
| 插件有未确认单项效果 | 保留现场并报告需查证/恢复；维护不把未知效果当作可重做。 |

补办仍使用新的调用标识和当前授权。派生页若内容相同，仅在现有发布回执、归属、核心完成日志及当前来源均可核验时复用已确认效果；保留原操作标识并报告未重写。文件内容相同本身不证明发布成功。该只读核对不改变核心写入确认与恢复规则。

## 步骤与验收

- [x] 参数化测试页面新增、更新、移动、回收、恢复和链接变更；复合写入给同一插件一次，只交给它订阅且获准的通知。查询、无变化、预演、未确认不发页面变更通知。
- [x] 覆盖确认后释放核心写锁再启动插件；忙碌和超时后下次按现状补办。插件结果缺失不覆盖正文成功；禁止正文失败触发假成功。
  查询与确认写入已接通维护机会，使用新的调用标识与空通知按现状计算。未知单项效果保留并阻断自动补办，须另行查证和恢复。
- [ ] 用两个隔离根验证设置可复制、本机启用和授权不复制；停用后显式重启沿用仍有效的授权，卸载后重装必须重授。卸载只清明示归属且可重建的缓存；验证设置、派生页、回执不变。
  已验证复制 Wiki 不复制安装或授权，停用/重启及卸载/重装授权边界，以及卸载后派生页、未知归属文件与只读回执保留。卸载只撤销本机安装、授权和待办；普通设置编码、同步和可重建缓存登记接口尚未交付，保持待决。
- [ ] 实现登记、调度及超时结果，分别执行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_lifecycle.py -q` 和 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_notices.py -q`。记录测试所用根和真实终端入口，提交。
  六类通知、维护补办和已交付的生命周期行为已通过真实入口；该项仍等待剩余设置与缓存行为的组合验收。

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

本任务的通知与维护部分可单独评审。普通 Wiki 设置目前没有独立的存储编码或管理接口；清单中的通知参数仍随本机安装包保存，不能当作已实现设置同步。插件也没有可登记的缓存接口，因此卸载保留所有未分类磁盘文件。普通设置、可重建缓存、插件回执与恢复接线，以及正式 CLI / ABI 和根范围决策仍待后续工作；显式 `recover` 收敛旧操作时不伪造新页面通知，也不重放已确认的插件效果。
