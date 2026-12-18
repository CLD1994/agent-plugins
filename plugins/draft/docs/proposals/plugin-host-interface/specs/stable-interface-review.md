# 首版插件接口评审清单

[提案](../proposal.md) · [首版行为规格](plugin-host.md#首版支持的-wiki) · [开发分支实验接口](experimental-yaml.md) · [对抗评审](adversarial-interface-review.md) · [安装设计评审](package-sources-review.md)

**已确定的范围：** 正式插件只支持已登记、使用 YAML 页头的 Wiki。旧格式 Wiki 不需要迁移来维持原有核心能力。本文整理需要冻结的接口，不是正式接口文档，也不表示版本已经发布。

对照候选包验收记录 `a8f7974`。当前入口仍需要 `--experimental`，当前 Wasm 导入模块仍是 `draft_experimental_1`。下表里的命令名和字段用于评审，与当前候选实现对照；公开版本号、正式导入模块名及实验包过渡规则须经评审后定稿。

## Agent 使用的命令

下表命令都以 `draft plugin` 开头。根目录由 `--root` 或核心既有选根规则确定；机器可读调用使用 `--json`。帮助可以列出用法，但不能因为打印帮助就访问 Wiki 或启动插件。

| 用途 | 候选命令与关键参数 | 要核对的可观察行为 |
| --- | --- | --- |
| 安装、显式升级 | `install PACKAGE --publisher-key KEY`；互斥来源 `--git URL --ref REV [--subdir DIR]`、`--npm NAME@VERSION [--registry URL]`，远端需 `--install-id ID32`，升级再传 `--upgrade --expect-installed SHA256` | 三种来源共用签名、身份与授权校验。结果包含核验后的包摘要、来源及安装 ID；安装不启用、不授权，升级不能扩大原授权。[来源契约](package-sources-review.md)。 |
| 命令发现、生命周期 | `commands`；`enable`、`disable` 加插件 ID；`uninstall ID [--uninstall-id ID32]` | 发现返回清单、参数与效果说明，不加载 Wasm；停用不撤权，卸载撤销执行资格但保留设置、派生页与查证证据。有请求 ID 的卸载可独立查证与恢复清理，旧操作不能影响重装后的授权。 |
| 写入和撤销授权 | `grant ID` 配 `--read`、`--publish`、`--write-metadata`、`--settings`、`--handoff`、`--use` 或 `--provide`；`revoke ID` | 授权是本机状态，变更只对下一条命令生效；`revoke` 当前清除该插件对该 Wiki 的授权，不是撤掉某个参数指定的一条。 |
| 查找和选择能力 | `capabilities ID NAME@MAJOR --scope PATH`；`select-capability ID NAME@MAJOR --scope PATH` 加 `--provider ID` 或 `--clear` | 查找不运行 Wasm；区分可用、无提供方、歧义和不可用。只在请求与双方授权的交集内转交，不按安装顺序选。 |
| 主动调用插件 | `invoke ID ENTRY --arguments JSON --invocation-id ID32` | 调用 ID 由 Agent 预先保存。接管仍须同时给出 `--take-over PAGE` 与 `--expect-sha256 HASH`。显式刷新走插件命令；通过回执确认目标写入后，Agent 用 shell 读取。 |
| 查询上限、查证和恢复 | `metadata-limit [--pages N]`；`install-receipt ID32`；`uninstall-receipt ID32`；`recover-uninstall ID32`；`receipt ID32`；`recover-publication ID32 OP`；`recover-metadata ID32 OP`；`handoff-receipt TRASH`；`recover-handoff TRASH` | 不传 `--pages` 只读。交接查证可按 `--attempt` 或已有 `--expect` 定位；恢复保留原操作身份。需要在回复丢失后查找卸载时，Agent 发起前保存卸载 ID；查证只读，恢复只补办无效配置和拥有的缓存清理。只读查证不重新执行、重试或推进维护。核对哪些操作需要单独 ID，不能用重新调用插件代替。 |

## 机器可读结果和错误

| 结果 | 候选字段和语义 | 发布前要验证 |
| --- | --- | --- |
| 已受理插件调用 | `plugin_id`、`invocation_id`、`status`、`effects`、`error`、`notices`、`details`；运行状态为 `completed`、`failed`、`busy`、`unconfirmed` | 调用成功不是文件或外部动作成功。核心操作、运行结果、单项效果和证据分别读。候选实现对 `invoke` 已完成返回 0，其余运行状态返回 3；查证读到未确认的效果不等于查证命令失败。 |
| 独立效果 | 发布用目标路径和操作 ID；批量写用完整目标清单和同一操作 ID；交接用回收条目和尝试标识 | 写入、未改、拒绝、未写、回滚、未确认不能折叠为布尔值。只有证明未写且原尝试不能再写，才允许结案为未写。 |
| 请求不能受理或无法执行 | 优先评审候选错误码：根或页头 `plugin.root_scope_unverified`、`plugin.page_protocol_unsupported`；身份 `plugin.not_installed`、`plugin.ambiguous`；权限/启停 `plugin.permission_denied`、`plugin.disabled`；兼容 `plugin.interface_incompatible`、`plugin.capability_unsupported`；证据 `plugin.sources_changed` | 按「触发条件 → 退出码 → JSON 外壳与字段 → Agent 下一步」冻结。尤其不能把命令外层 `error.code` 与调用结果内的 `error`、或者超时与未写入混为一谈。上述列表是优先审查项，不是完整错误码承诺。 |

## 插件包、通知与 Wasm 导入

- **静态清单。** 核对签名、发布者身份、命令参数、运行时接口版本和 `runtime` 字段：`abi`、`required_capabilities`、`subscriptions`、`notification`、`wiki_settings`、`uses`、`provides`、`publishes_notices`、`maintenance`。声明不等于授予权限。正式发布前用独立样例验证清单未知必需字段以及旧版包的拒绝路径。
- **宿主导入。** 当前全部参数与返回值使用 Wasm `i32`。括号内是候选参数个数，用于核对签名而不是代替参数说明：入口 `argument(4)`、`context(2)`；读取 `setting(4)`、`pages(4)`、`page_count(1)`、`page_path(4)`、`page_read(4)`、`page_links(4)`、`metadata_read(5)`；写入 `metadata_update(2)`、`publish(4)`；能力及通知 `capability_query(4)`、`capability_result(2)`、`emit_notice(4)`；回收 `trash_candidates(3)`、`trash_inspect(4)`、`trash_handoff(4)`。评审时补齐各参数顺序、字节编码、返回值、缓冲区不足与调用失败的行为，以及各入口对应的授权和退出约定。
- **事件。** [六类核心通知](plugin-host.md#触发与补办)须分别验明名称、负载和触发条件；只含定位信息。同一已确认写入合并投递，单插件最多一次。域事件按清单和授权发出，维护机会不冒充页面变更。
- **版本与过渡。** 推荐正式入口不再依靠 `--experimental`，稳定导入模块与实验模块分开；不默认将已签名实验包、本机授权、回执和待恢复操作视为可直接升级。评审时分别决定如何拒绝不兼容包、是否支持显式重新签名和安装、现有实验回执怎样独立查证。无需为了宣布正式接口而迁移生产 Wiki。

## 评审之后

先关闭[对抗评审](adversarial-interface-review.md)的阻断项，确认三来源的安装契约、正式命令、导入模块与过渡规则。再按[任务 12](../../../../../../.scratch/draft-plugin-host/issues/12-stable-interface-review.md)把它们变成同包验收：已登记 YAML 正向；旧格式和未登记根反向；旧日用核心行为回归。贴上可重新核验的候选包与命令证据后，才可提出冻结和发布。
