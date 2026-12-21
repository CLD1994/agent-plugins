# Draft 首版插件命令与结果

[提案](../proposal.md) · [首版行为规格](plugin-host.md#首版支持的-wiki) · [开发分支实验接口](experimental-yaml.md) · [对抗评审](adversarial-interface-review.md) · [安装设计评审](package-sources-review.md)

**已确定的范围：** 正式插件只支持已登记、使用 YAML 页头的 Wiki。旧格式 Wiki 不需要迁移来维持原有核心能力。本页说明命令和返回结果；发布状态见提案。

正式安装和运行使用 `draft_1`，不需要 `--experimental`。实验包只在显式兼容入口受理，不参与核心自动调度。已经发生的旧操作仍可按原编号查证；需要恢复时，由 Agent 显式请求。下文列出验收范围，发布状态以同包验收为准。

## 准备 Wiki、安装并运行插件

使用已登记的 YAML Wiki。已有这样的 Wiki 时，直接从插件安装开始。要从空目录创建一个，用 `draft init ROOT --experimental-yaml`。这个参数只为**新 Wiki**选择 YAML 页头并登记；它不会迁移旧 Wiki，也不会安装、启用或授权插件。旧格式 Wiki 可以继续用原来的核心命令。

以下例子使用主题计数插件。将 `ROOT`、`PACKAGE`、`PUBLISHER_KEY` 和 `PLUGIN_ID` 换成实际路径与标识。公钥由维护者独立核实，不从下载源自动信任。

1. 安装已签名的正式包：`draft plugin install PACKAGE --publisher-key PUBLISHER_KEY --root ROOT --json`。记录返回的完整 `plugin_id`。安装不启用，也不授予权限。
2. 查看插件提供的命令和参数：`draft plugin commands --root ROOT --json`。它不会运行插件。也可在安装前使用 `draft plugin inspect MANIFEST --json` 查看本地清单；这不是验签，也不需要 Wiki。
3. 分别启用并按用途授权。例如，允许计数器读取 `pages/` 并发布 `pages/count.md`：
   ```sh
   draft plugin enable "$PLUGIN_ID" --root "$ROOT" --json
   draft plugin grant "$PLUGIN_ID" --read pages --publish pages/count.md --root "$ROOT" --json
   ```
4. 保存一个新的 32 位十六进制调用编号，再运行清单声明的命令。例如：
   ```sh
   draft plugin invoke "$PLUGIN_ID" refresh \
     --arguments '{"topic":"pages","target":"pages/count.md"}' \
     --invocation-id "$INVOCATION_ID" --root "$ROOT" --json
   ```
5. 结果丢失或未确认时，用 `draft plugin receipt INVOCATION_ID --root ROOT --json` 查原调用。确认派生页已发布后，再用文件读取工具打开正文；已查到文件不等于本次发布已确认。只有需要补办原操作时才走对应恢复命令。

`--experimental` 选择插件的实验兼容入口，和初始化 Wiki 的 `--experimental-yaml` 不是同一个开关。用正式包按上述步骤工作时，不传 `--experimental`。

## Agent 使用的命令

下表命令都以 `draft plugin` 开头。根目录由 `--root` 或核心既有选根规则确定；机器可读调用使用 `--json`。帮助可以列出用法，但不能因为打印帮助就访问 Wiki 或启动插件。

| 用途 | 命令与关键参数 | 行为 |
| --- | --- | --- |
| 安装、显式升级 | `install PACKAGE --publisher-key KEY`；互斥来源 `--git URL --ref REV [--subdir DIR]`、`--npm NAME@VERSION [--registry URL]`，远端需 `--install-id ID32`，升级再传 `--upgrade --expect-installed SHA256` | 三种来源共用签名、身份与授权校验。结果包含核验后的包摘要、来源及安装 ID；安装不启用、不授权，升级不能扩大原授权。[来源契约](package-sources-review.md)。 |
| 命令发现、生命周期 | `commands`；`enable`、`disable` 加插件 ID；`uninstall ID [--uninstall-id ID32]` | 发现返回清单、参数与效果说明，不加载 Wasm；停用不撤权，卸载撤销执行资格但保留设置、派生页与查证证据。有请求 ID 的卸载可独立查证与恢复清理，旧操作不能影响重装后的授权。 |
| 写入和撤销授权 | `grant ID` 配 `--read`、`--publish`、`--write-metadata`、`--settings`、`--handoff`、`--use` 或 `--provide`；`revoke ID` | 授权是本机状态，变更只对下一条命令生效；`revoke` 当前清除该插件对该 Wiki 的授权，不是撤掉某个参数指定的一条。 |
| 查找和选择能力 | `capabilities ID NAME@MAJOR --scope PATH`；`select-capability ID NAME@MAJOR --scope PATH` 加 `--provider ID` 或 `--clear` | 查找不运行 Wasm；区分可用、无提供方、歧义和不可用。只在请求与双方授权的交集内转交，不按安装顺序选。 |
| 主动调用插件 | `invoke ID ENTRY --arguments JSON --invocation-id ID32` | 调用 ID 由 Agent 预先保存。接管仍须同时给出 `--take-over PAGE` 与 `--expect-sha256 HASH`。显式刷新走插件命令；通过回执确认目标写入后，Agent 用 shell 读取。 |
| 查询上限、查证和恢复 | `metadata-limit [--pages N]`；`install-receipt ID32`；`uninstall-receipt ID32`；`recover-uninstall ID32`；`receipt ID32`；`recover-publication ID32 OP`；`metadata-receipt ID32 OP`；`recover-metadata ID32 OP`；`handoff-receipt TRASH`；`recover-handoff TRASH` | 不传 `--pages` 只读。正式交接查证可用 `--attempt` 指定尝试编号；`--expect` 只用于带 `--experimental` 的旧内置回收查证。恢复保留原操作身份。需要在回复丢失后查找卸载时，Agent 发起前保存卸载 ID；查证只读，恢复只补办无效配置和拥有的缓存清理。只读查证不重新执行、重试或推进维护。核对哪些操作需要单独 ID，不能用重新调用插件代替。 |

## 机器可读结果和错误

| 结果 | 字段和语义 | 如何判断 |
| --- | --- | --- |
| 已受理插件调用 | `plugin_id`、`invocation_id`、`status`、`effects`、`error`、`notices`、`details`；运行状态为 `completed`、`failed`、`busy`、`unconfirmed` | 调用成功不是文件或外部动作成功。核心操作、运行结果、单项效果和证据分别读。`invoke` 已完成返回 0，其余已受理的运行状态返回 3；查询命令成功读到未确认的效果仍返回 0。 |
| 独立效果 | 发布用目标路径和操作 ID；批量写用完整目标清单和同一操作 ID；交接用回收条目和尝试标识 | 写入、未改、拒绝、未写、回滚、未确认不能折叠为布尔值。只有证明未写且原尝试不能再写，才允许结案为未写。 |
| 请求不能受理或无法执行 | 常见错误码：根或页头 `plugin.root_scope_unverified`、`plugin.page_protocol_unsupported`；身份 `plugin.not_installed`、`plugin.ambiguous`；权限/启停 `plugin.permission_denied`、`plugin.disabled`；兼容 `plugin.interface_incompatible`、`plugin.capability_unsupported`；证据 `plugin.sources_changed` | 命令拒绝时读取 `error.code`；已受理的 `invoke` 中，`error` 描述插件运行，已确认的 `effects` 仍有效。超时不代表未写入。这里仅列出常见错误。 |

### 退出码与错误对象

| 退出码 | 怎样读结果 |
| --- | --- |
| `0` | 命令完成。只读查证可以成功返回 `unconfirmed`；这不是原动作成功。 |
| `2` | 参数或领域规则拒绝请求。先改参数、根目录或授权；解析命令行参数失败时，以命令行诊断为准，不假定有 JSON。 |
| `3` | 已受理的插件运行未完成，或发生 `operation.*` 错误。用 `invoke` 的运行状态和 `effects` 区分已确认效果与未确认状态；查证和恢复命令失败时读取 `error.code`。 |
| `4` | 运行时 I/O 失败。不要因失败而换新编号重发写入、安装或交接；先查原请求的回执。 |

`--json` 对已受理的 `invoke` 返回运行结果，运行中的错误以 `error` 表示。拒绝受理时返回独立错误对象。首版的专用查证和恢复命令失败时只返回 `{"error":{"code":"…"}}`，不附猜测的状态；带 `--experimental` 的兼容命令保留原输出。不能只靠退出码判断原操作是否写入。

## 插件包、通知与 Wasm 导入

- **静态清单。** 核对签名、发布者身份、命令参数、运行时接口版本和 `runtime` 字段：`abi`、`required_capabilities`、`subscriptions`、`notification`、`wiki_settings`、`uses`、`provides`、`publishes_notices`、`maintenance`。声明不等于授予权限。正式发布前用独立样例验证清单未知必需字段以及旧版包的拒绝路径。
- **宿主导入。** [Wasm 调用约定](wasm-call-contract.md)逐项给出参数顺序、编码、权限、返回及副作用。正式包的导入命名和安装及自动调度须与版本切换一起验收。
- **事件。** [六类核心通知](plugin-host.md#触发与补办)须分别验明名称、负载和触发条件；只含定位信息。同一已确认写入合并投递，单插件最多一次。域事件按清单和授权发出，维护机会不冒充页面变更。
- **版本与过渡。** 正式入口和实验入口分别选择对应的包与 Wasm 导入模块。两种包不能作为同一接口原地升级，也不沿用另一接口的授权。保留原回执的独立查证与按原操作恢复，不借兼容入口推进旧插件的自动待办。生产 Wiki 迁移不属于本次验收。

## 正式入口评审：新命令与旧回执分开

首版允许已登记的 YAML Wiki 使用正式插件。旧格式 Wiki 继续使用核心操作，包括原有查询触发的内置回收，但不启动插件，也不推进插件维护。无根帮助和指定本地清单的静态检查不需要登记 Wiki；它们不列出某个 Wiki 的安装状态，也不启动插件。根资格只判断能否进入，不能替代每条命令的授权或包兼容检查。

### 根资格对照

| Wiki | 正式插件行为 |
| --- | --- |
| 已登记并启用 YAML 页头 | 可进入管理、调用、查证和恢复；仍分别核对插件身份、版本和权限。 |
| 已登记旧格式 | 不启用正式插件；核心功能及旧内置回收的兼容查证仍可用。 |
| 未登记、候选根或未启用 YAML 页头 | 拒绝对应的正式插件操作，不建立插件状态。 |

### 升级后查证实验版操作

**正式版通过独立的只读入口查证旧实验回执。** 例如旧插件写了两页，终端在显示结果前退出。维护者可以凭原编号查看已有证据，不必重新安装旧包、恢复授权或运行旧插件；证据不足时只报告未确认。可能改变文件的恢复另走显式入口，由维护者确认权限。正式命令、自动调度和新包安装一律不继承实验身份。

任务 12 的验收：用真正由旧候选产生的已完成和未确认记录，分别验读取、无证据、显式恢复与不重跑；再对照三种根资格，验普通入口与自动调度。正式命令拼写、结果字段和 ABI 仍单独评审。

### 批量写入查证返回的 JSON

Agent 用回执决定能否继续依赖这批写入，或是否需要等待和查证。找到记录后，Draft 返回操作编号、完整目标清单和整批状态；不在这个结果里混入插件的退出状态。只有需要说明为何仍不能确认时，才返回 `reason`。查询自身失败则返回 `error`，不附带推测的写入状态。

| 查询结果 | JSON 示例 | Agent 据此怎么做 |
| --- | --- | --- |
| 已确认两页写完 | `{"operation_id":"op-42","targets":["A.md","B.md"],"status":"updated"}` | 不重写；下一步需要当前正文时再读页面。 |
| 查到操作，但证据不足 | `{"operation_id":"op-42","targets":["A.md","B.md"],"status":"unconfirmed","reason":"insufficient_evidence"}` | 不重跑、不报成功；先找足够的证据。 |
| 查询未找到该回执 | `{"error":{"code":"plugin.receipt_missing"}}` | 核对 Wiki 和操作编号；不据此判断原操作未写入。 |

版本号留在 Draft 管理的磁盘记录里。Draft 选择对应的读取器，将核实的旧记录转换为上述查询格式，不改写原记录。没有记录、记录格式不支持和已有记录但证据不足须区分。在汇总多种效果的调用回执中，效果类型用于区分批量写入、派生页发布和回收站交接；专门查询批量写入时无需再次标注类型。其他命令的返回字段、其余错误码和改写文件的恢复条件仍单独评审。

### 安装、卸载和插件交接的查证结果

这些命令只按原编号查持久证据，不显示当前安装状态，不启动插件，也不补办操作。有记录但仍未确认时，查询本身成功；找不到记录时返回查询错误，不能断定操作没发生。错误和批量查证使用同样的 `error.code` 外壳。

| 命令与已经核对的事实 | 返回字段和 Agent 下一步 |
| --- | --- |
| `install-receipt ID`：安装登记已确认 | `install_id`、`status: installed`、`plugin_id`、`digest`、`source`。核对实际安装的是哪份包，按需要继续显式启用和授权。旧回执不证明该包此刻仍然装着。 |
| 同一安装请求已固定来源，未取得提交证据 | `install_id`、`status: unconfirmed`、`source`。保留原编号与固定来源，不换编号重装。 |
| `uninstall-receipt ID`：已确认移除登记 | `uninstall_id`、`plugin_id`、`status: removed`、`grant_cleanup`、`cache_cleanup`。授权文件为 `pending`，或授权已清理但缓存仍为 `deferred` 时，可显式补办原卸载的清理；`superseded` 表示旧清理已被后续操作取代，不能触碰新安装。缓存标为 `preserved_unverified` 时保留文件，不建议重试或强制删除。 |
| `handoff-receipt TRASH [--attempt ATTEMPT]`：查到一次插件交接 | `trash_id`、`attempt`、`status`。系统接收和 Draft 收尾均确认时为 `confirmed`；系统已接收但 Draft 尚待收尾时为 `accepted`，可另行恢复原尝试，不再次交接；缺少接收证明时为 `unconfirmed`，不自动重试。没有尝试编号时查该条目记录的尝试；指定编号时必须精确匹配。 |
| 未找到对应记录或查询证据不能核对 | 不返回推测的效果。安装与卸载未找到分别为 `plugin.install_receipt_missing`、`plugin.uninstall_receipt_missing`；插件交接保留对应的缺失、编号不符、证据不一致错误。 |

正式交接查证只读插件尝试，不能在没查到时改查旧内置条目，否则会把不同证据回答成同一操作。旧内置查证继续使用原实验兼容入口，支持 `--expect`；它不生成尝试编号。实验形式继续返回原字段。本节只收口查证，不改变安装、卸载、恢复或交接动作。

### 调用总回执与单次发布恢复

`receipt INVOCATION` 查原调用，返回 `invocation_id`、`plugin_id`、`status` 和 `effects`。若记录了运行错误，加 `error.code`；运行失败不改变任何已经核实的效果。只读查询不返回正文，不重新运行插件，不恢复操作。找不到调用时返回查询错误 `plugin.receipt_missing`，不返回效果。

| 效果 | 返回及判断 |
| --- | --- |
| 派生页发布 `kind: publication` | `operation_id`、`target`、`status`。有文件提交证据但归属未确认时仍返回 `unconfirmed`，附 `reason: file_write_confirmed`；有回滚证据时为 `rolled_back`；其他未确认效果附 `insufficient_evidence`。只有 `published` 表示该次发布已确认。 |
| 批量页头写入 `kind: metadata` | 同单批查证的字段：`operation_id`、`targets`、`status`，需要时加 `reason`。已核实的完成、回滚和未改可以直接报告，不另返回一份证据列表。 |
| 插件回收交接 `kind: trash_handoff` | `trash_id`、`attempt`、`status`，与该次交接的只读证据一致。 |

`recover-publication INVOCATION OPERATION` 仅恢复该次发布的归属记录，沿用当前的安装、授权和文件身份检查，不改页面正文。成功只返回这次发布的 `operation_id`、`target`、`status`。重复恢复已确认的操作不会重写。目标被替换、权限不够或证据不足时，返回 `error.code`，不返回猜测的结果。带 `--experimental` 的入口保留原输出。

### 正式管理与收尾命令

| 操作 | 不加实验参数时的行为 |
| --- | --- |
| `commands` | 只列出本 Wiki 已登记的正式插件命令、参数和效果说明；不启动插件。 |
| `enable`、`disable`、`grant`、`revoke`、`uninstall` | 只作用于当前正式登记。完整身份及短名均在正式集合内查找；只有实验登记匹配时返回 `plugin.interface_incompatible`，不能改动另一套登记。管理回复返回实际确认的插件完整身份。卸载请求号绑定发起入口；旧实验卸载可查询或恢复，不能借正式卸载命令重新提交。 |
| `capabilities`、`select-capability` | 正式入口的调用方必须是正式插件。只展示或选择与调用方使用同一宿主接口的提供方；不启动插件。 |
| `metadata-limit` | 查或改这个 Wiki 的单批页数上限；它不是某个包的权限。读取不写入，设置不启动插件。 |
| `recover-uninstall`、`recover-handoff` | 按原记录继续收尾，不重新执行卸载或系统回收。成功用各自只读回执的简洁字段；失败返回 `error.code`。卸载收尾不能撤销后来安装的授权；已接收的回收交接只补 Draft 的收尾，未确认的交接不重送。 |

显式保留的实验管理入口继续保持原有登记操作和输出结构，不改变正式执行、自动调度或正式的能力转交边界。只有已登记并启用 YAML 的 Wiki 可进入正式插件管理。

## Wasm 插件作者

清单、签名包和来源验证见[安装包契约](package-sources-review.md)，宿主函数及可用能力见[Wasm 调用约定](wasm-call-contract.md)。不要依赖内部记录的字段或存放位置。
