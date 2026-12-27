# 插件命令与结果

## 插件命令接口

下表命令都以 `draft plugin` 开头。根目录由 `--root` 或核心既有选根规则确定；机器可读调用使用 `--json`。帮助可以列出用法，但不能因为打印帮助就访问 Wiki 或启动插件。

| 用途 | 命令与关键参数 | 行为 |
| --- | --- | --- |
| 安装、显式升级 | `install PACKAGE --publisher-key KEY`；互斥来源 `--git URL --ref REV [--subdir DIR]`、`--npm NAME@VERSION [--registry URL]`，远端需 `--install-id ID32`，升级再传 `--upgrade --expect-installed SHA256` | 三种来源共用签名、身份与授权校验。结果包含核验后的包摘要、来源及安装 ID；安装不启用、不授权，升级不能扩大原授权。[安装与升级](../../specs/plugins/installation.md#插件包身份与安装)。 |
| 命令发现、生命周期 | `commands`；`enable`、`disable` 加插件 ID；`inspect MANIFEST`；`uninstall ID [--uninstall-id ID32]` | 发现只列出 `commands` 中公开的命令、参数与效果说明，不把事件、维护、Hook 或能力的内部处理入口当作公开命令，不加载 Wasm；启用前核对必需依赖，缺失时返回诊断；停用不撤权，卸载撤销执行资格但保留设置、派生页与查证证据。有请求 ID 的卸载可独立查证与恢复清理，旧操作不能影响重装后的授权。 |
| 写入和撤销授权 | `grant ID` 配 `--read`、`--publish`、`--write-metadata`、`--settings`、`--use` 或 `--provide`；`revoke ID` | 授权是本机状态，变更只对下一条命令生效；`revoke` 当前清除该插件对该 Wiki 的授权，不是撤掉某个参数指定的一条。 |
| 查找和选择能力 | `capabilities ID NAME@MAJOR --scope PATH`；`select-capability ID NAME@MAJOR --scope PATH` 加 `--provider ID` 或 `--clear` | 查看依赖和接口提供方不运行 Wasm；区分可用、无提供方、歧义和不可用。具体依赖固定指定插件；接口依赖支持显式选择，不按安装顺序选择。实际调用按能力授权、依赖及操作范围核验。 |
| 主动调用插件 | `invoke ID ENTRY --arguments JSON --invocation-id ID32` | 调用 ID 由 Agent 预先保存。接管仍须同时给出 `--take-over PAGE` 与 `--expect-sha256 HASH`。显式刷新走插件命令；通过回执确认目标写入后，Agent 用 shell 读取。 |
| 查询上限、查证和恢复 | `metadata-limit [--pages N]`；`install-receipt ID32`；`uninstall-receipt ID32`；`recover-uninstall ID32`；`receipt ID32`；`recover-publication ID32 OP`；`metadata-receipt ID32 OP`；`recover-metadata ID32 OP` | `metadata-limit` 不传 `--pages` 时只读。恢复保留原操作身份。需要在回复丢失后查找卸载时，Agent 发起前保存卸载 ID；查证只读，恢复仅补办对应的未完成操作；卸载恢复仅清理旧授权和可重建缓存。只读查证不重新执行、重试或推进维护。不能用重新调用插件代替原请求的查证。 |


## 命令结果与退出码

已由 Draft 处理的请求拒绝或查证失败，在 JSON 输出中以 `error.code` 表达错误分类，不附推测的操作状态。命令行解析失败时，以实际解析诊断为准，不保证有 JSON。插件命令使用以下退出码：

| 退出码 | 插件命令自身的结果 |
| --- | --- |
| 0 | 命令完成。 |
| 2 | 参数或领域规则拒绝。 |
| 3 | 已受理的操作未完成或出错。 |
| 4 | 运行时 I/O 失败。 |

查证命令成功取得未确认的操作回执时，退出码为 0；被查操作的结果仍由回执状态表达。执行命令失败不改变已经确认的操作效果。行为要求见[插件命令的失败结果](../../specs/operations/results.md#插件命令的失败结果)。

## 命令错误映射

| 拒绝原因 | 错误码 |
| --- | --- |
| 插件不存在或简称不唯一 | `plugin.not_installed` 或 `plugin.ambiguous` |
| 插件没有权限或未启用 | `plugin.permission_denied` 或 `plugin.disabled` |
| 宿主接口不兼容或要求不支持的能力 | `plugin.interface_incompatible` 或 `plugin.capability_unsupported` |
| 字段操作需要的页面协议不支持 | `plugin.page_protocol_unsupported` |
| 提交依据变化 | `plugin.sources_changed` |

`receipt INVOCATION` 用原调用编号查证已保存的运行及单项操作证据，不重新执行插件，不替代主动命令的正常业务结果。

## 操作回执的 JSON 格式

回执查证与恢复的行为分别见[插件操作回执](../../specs/plugins/receipts.md)和[中断恢复](../../specs/operations/recovery.md)。这里定义公开 JSON 表达；磁盘回执的格式版本不作为公开查询结果字段。旧版受支持的记录通过同一公开接口查证。

### 批量字段更新回执

返回原 `operation_id`、完整 `targets` 和整批 `status`。仅在需要说明为何未确认时附 `reason`，不含插件退出状态、效果类型或内部格式版本。

例如：

```json
{"operation_id":"op-42","targets":["A.md","B.md"],"status":"updated"}
```

```json
{"operation_id":"op-42","targets":["A.md","B.md"],"status":"unconfirmed","reason":"insufficient_evidence"}
```

未找到回执返回 `{"error":{"code":"plugin.receipt_missing"}}`，不附推测的写入状态。

### 安装与卸载回执

安装登记已确认时返回 `install_id`、`status: installed`、`plugin_id`、`digest`、`source`。已固定来源但无提交证据时返回 `install_id`、`status: unconfirmed` 和 `source`。

已确认移除登记时返回 `uninstall_id`、`plugin_id`、`status: removed`、`grant_cleanup` 和 `cache_cleanup`。授权清理 `pending` 表示尚待清理，缓存清理 `deferred` 表示清理推迟；`superseded` 表示旧清理已被后来操作取代；`preserved_unverified` 表示无法证明缓存可以删除。找不到回执分别返回 `plugin.install_receipt_missing`、`plugin.uninstall_receipt_missing`。

### 派生页发布回执

返回 `operation_id`、`target`、`status`，分别表示操作编号、目标页面和发布状态。只有 `published` 表示发布已确认；文件写完但归属未确认时返回 `unconfirmed` 和 `reason: file_write_confirmed`；有回滚证据时为 `rolled_back`；其他证据不足的未确认效果附 `insufficient_evidence`。
