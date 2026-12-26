# Draft 插件命令与结果

[插件行为规格](plugin-host.md) · [Wasm 接口](wasm-call-contract.md)

## 使用插件

插件命令统一位于 `draft plugin`。安装签名包后，Agent 可以查看其静态命令清单，显式启用并配置授权，再按完整插件身份与命令名调用。安装、发现、启用、授权、运行与查证是独立操作，不因完成其中一步而隐式完成其他步骤。

明确需要重新生成派生页时，Agent 调用插件命令；通过原操作回执确认写入后，使用已有文件读取工具打开页面。读取现有文件不运行插件。

## Agent 使用的命令

下表命令都以 `draft plugin` 开头。根目录由 `--root` 或核心既有选根规则确定；机器可读调用使用 `--json`。帮助可以列出用法，但不能因为打印帮助就访问 Wiki 或启动插件。

| 用途 | 命令与关键参数 | 行为 |
| --- | --- | --- |
| 安装、显式升级 | `install PACKAGE --publisher-key KEY`；互斥来源 `--git URL --ref REV [--subdir DIR]`、`--npm NAME@VERSION [--registry URL]`，远端需 `--install-id ID32`，升级再传 `--upgrade --expect-installed SHA256` | 三种来源共用签名、身份与授权校验。结果包含核验后的包摘要、来源及安装 ID；安装不启用、不授权，升级不能扩大原授权。[安装与升级](plugin-host.md#安装与升级)。 |
| 命令发现、生命周期 | `commands`；`enable`、`disable` 加插件 ID；`inspect MANIFEST`；`uninstall ID [--uninstall-id ID32]` | 发现返回清单、参数与效果说明，不加载 Wasm；停用不撤权，卸载撤销执行资格但保留设置、派生页与查证证据。有请求 ID 的卸载可独立查证与恢复清理，旧操作不能影响重装后的授权。 |
| 写入和撤销授权 | `grant ID` 配 `--read`、`--publish`、`--write-metadata`、`--settings`、`--use` 或 `--provide`；`revoke ID` | 授权是本机状态，变更只对下一条命令生效；`revoke` 当前清除该插件对该 Wiki 的授权，不是撤掉某个参数指定的一条。 |
| 查找和选择能力 | `capabilities ID NAME@MAJOR --scope PATH`；`select-capability ID NAME@MAJOR --scope PATH` 加 `--provider ID` 或 `--clear` | 查找不运行 Wasm；区分可用、无提供方、歧义和不可用。只在请求与双方授权的交集内转交，不按安装顺序选。 |
| 主动调用插件 | `invoke ID ENTRY --arguments JSON --invocation-id ID32` | 调用 ID 由 Agent 预先保存。接管仍须同时给出 `--take-over PAGE` 与 `--expect-sha256 HASH`。显式刷新走插件命令；通过回执确认目标写入后，Agent 用 shell 读取。 |
| 查询上限、查证和恢复 | `metadata-limit [--pages N]`；`install-receipt ID32`；`uninstall-receipt ID32`；`recover-uninstall ID32`；`receipt ID32`；`recover-publication ID32 OP`；`metadata-receipt ID32 OP`；`recover-metadata ID32 OP` | `metadata-limit` 不传 `--pages` 时只读。恢复保留原操作身份。需要在回复丢失后查找卸载时，Agent 发起前保存卸载 ID；查证只读，恢复仅补办对应的未完成操作；卸载恢复仅清理旧授权和可重建缓存。只读查证不重新执行、重试或推进维护。不能用重新调用插件代替原请求的查证。 |

## 机器可读结果和错误

通过 `--json` 请求机器可读结果。核心命令及插件的主动命令只返回与调用者请求有关的结果；额外的插件执行证据由查证入口提供。请求无法受理时，返回 `error.code`，不附推测的操作状态。

| 情况 | 结果 |
| --- | --- |
| 查证到已经确认的操作 | 返回原操作编号、必要目标标识和确认状态。 |
| 找到操作但证据不足 | 返回 `unconfirmed`，需要时提供原因；不将其报为未执行。 |
| 查证不到对应记录或记录无法核对 | 返回查询错误，不推断原操作的执行状态。 |

退出码表示本次 CLI 命令自身的结果。查证命令成功返回未确认状态，不代表被查操作成功；执行命令的错误也不代表此前确认的效果未发生。

| 退出码 | 含义 |
| --- | --- |
| `0` | 命令完成。 |
| `2` | 参数或领域规则拒绝请求。 |
| `3` | 已受理的操作未完成，或发生操作错误。 |
| `4` | 运行时 I/O 失败。 |

若命令行参数解析失败，以解析诊断为准，不假定有 JSON。

| 拒绝原因 | 错误码 |
| --- | --- |
| 插件不存在或简称不唯一 | `plugin.not_installed` 或 `plugin.ambiguous` |
| 插件没有权限或未启用 | `plugin.permission_denied` 或 `plugin.disabled` |
| 宿主接口不兼容或要求不支持的能力 | `plugin.interface_incompatible` 或 `plugin.capability_unsupported` |
| 字段操作需要的页面协议不支持 | `plugin.page_protocol_unsupported` |
| 提交依据变化 | `plugin.sources_changed` |

`receipt INVOCATION` 用原调用编号查证已保存的运行及单项操作证据，不重新执行插件，不替代主动命令的正常业务结果。

## 命令发现与版本

`commands` 从插件清单列出安装的插件命令、参数及效果说明，不执行插件。安装前的静态 `inspect` 只读取指定本地清单，不证明包已经验签或取得授权。接口版本独立于插件发行版版本；不兼容的包拒绝执行，查询已有历史回执不需要加载旧包。

[插件身份与兼容](plugin-host.md#命令发现、身份与兼容)

## 历史回执的查证

Draft 能按原编号读取已有受支持版本的持久回执，转换为查询结果格式，不改原记录、不重新安装、启用或运行原插件。读取不到对应证据时报告查询错误，不能确定原操作结果时报告未确认。显式恢复受当前适用的授权与原操作证据约束。

## 批量写入回执

Agent 用回执决定能否继续依赖这批写入，或是否需要等待和查证。找到记录后，Draft 返回操作编号、完整目标清单和整批状态；不在这个结果里混入插件的退出状态。只有需要说明为何仍不能确认时，才返回 `reason`。查询自身失败则返回 `error`，不附带推测的写入状态。

| 查询结果 | JSON 示例 | Agent 据此怎么做 |
| --- | --- | --- |
| 已确认两页写完 | `{"operation_id":"op-42","targets":["A.md","B.md"],"status":"updated"}` | 不重写；下一步需要当前正文时再读页面。 |
| 查到操作，但证据不足 | `{"operation_id":"op-42","targets":["A.md","B.md"],"status":"unconfirmed","reason":"insufficient_evidence"}` | 不重跑、不报成功；先找足够的证据。 |
| 查询未找到该回执 | `{"error":{"code":"plugin.receipt_missing"}}` | 核对 Wiki 和操作编号；不据此判断原操作未写入。 |

版本号留在 Draft 管理的磁盘记录里。Draft 选择对应的读取器，将核实的旧记录转换为上述查询格式，不改写原记录。没有记录、记录格式不支持和已有记录但证据不足须区分。专门查询批量写入时不重复标注效果类型。

## 安装和卸载回执

这些命令只按原编号查持久证据，不显示当前安装状态，不启动插件，也不补办操作。有记录但仍未确认时，查询本身成功；找不到记录时返回查询错误，不能断定操作没发生。错误和批量查证使用同样的 `error.code` 外壳。

| 命令与已经核对的事实 | 返回字段和 Agent 下一步 |
| --- | --- |
| `install-receipt ID`：安装登记已确认 | `install_id`、`status: installed`、`plugin_id`、`digest`、`source`。核对安装的是哪份包，按需要继续显式启用和授权。旧回执不证明该包此刻仍然装着。 |
| 同一安装请求已固定来源，未取得提交证据 | `install_id`、`status: unconfirmed`、`source`。保留原编号与固定来源，不换编号重装。 |
| `uninstall-receipt ID`：已确认移除登记 | `uninstall_id`、`plugin_id`、`status: removed`、`grant_cleanup`、`cache_cleanup`。授权文件为 `pending`，或授权已清理但缓存仍为 `deferred` 时，可显式补办原卸载的清理；`superseded` 表示旧清理已被后续操作取代，不能触碰新安装。缓存标为 `preserved_unverified` 时保留文件，不建议重试或强制删除。 |
| 未找到对应记录或查询证据不能核对 | 不返回推测的效果。安装与卸载未找到分别为 `plugin.install_receipt_missing`、`plugin.uninstall_receipt_missing`。 |

## 派生页发布回执与恢复

查证发布时仅返回实际操作及目标、状态和必要原因。

| 可观察状态 | 返回及判断 |
| --- | --- |
| 派生页发布 | `operation_id`、`target`、`status`。有文件提交证据但归属未确认时仍返回 `unconfirmed`，附 `reason: file_write_confirmed`；有回滚证据时为 `rolled_back`；其他未确认效果附 `insufficient_evidence`。只有 `published` 表示该次发布已确认。 |

`recover-publication INVOCATION OPERATION` 仅恢复该次发布的归属记录，沿用当前的安装、授权和文件身份检查，不改页面正文。成功只返回这次发布的 `operation_id`、`target`、`status`。重复恢复已确认的操作不会重写。目标被替换、权限不够或证据不足时，返回 `error.code`，不返回猜测的结果。
