# 评审并验收首版正式插件接口

> **给负责执行本计划的 Agent：** 逐项落实。用复选框跟踪验收。

**目标：** 在明确只有已登记 YAML Wiki 可运行正式插件的前提下，先评审公共命令、结果、错误码、包和 Wasm 接口，再验收正式入口。

**架构：** 显式命令和自动调度共享根资格判断。核心旧格式入口独立，查证与恢复分开，实验调用状态不能隐式升级成正式状态。

**参考：** [目标规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugin-host.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md) · [待评审接口](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/stable-interface-review.md) · [任务 11](11-contract-release-gate.md)

## 全局约束

沿用[实施计划](../map.md#全局约束)。评审前不冻结接口、不改业务入口，不发布或迁移旧 Wiki。完成任务 11 的实验验证不能代替正式入口验收。

---

Status: ready-for-human
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugin-host.md
  - plugins/draft/docs/proposals/plugin-host-interface/design.md
Parent: .scratch/draft-plugin-host/map.md

- [ ] 评审命令及参数、结果外壳、错误码、Wasm 导入与版本、包和回执的过渡规则；把确认结果收进接口契约。计划作者亲自对照提案、目标规格、技术设计和参考插件行为。
- [ ] 确认[正式入口与旧回执的分工](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/stable-interface-review.md#正式入口评审新命令与旧回执分开)。将已确认的旧回执读取方式、哪些操作需要显式恢复、以及不再启动旧插件写成行为契约。验收用旧安装包生成的真实记录，对照已确认、未确认及没有回执三类结果。
- [ ] 按[批量写入查证 JSON](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/stable-interface-review.md#批量写入查证返回的-json)分别验收：已写入返回批次与目标；证据不足返回未确认及原因；未找到回执返回查询错误，不推断写入状态。新旧磁盘记录通过同一输出契约查证，查询不修改原记录，不启动插件。
- [ ] 通过评审后再形成实施任务。以同一包验收：已登记 YAML 正向；已登记旧格式、候选或未登记根反向。显式拒绝不写插件状态；旧根核心写入、查询和恢复不启动插件。帮助、查证及预演各自保持无插件副作用。
- [ ] 对照现有两页字段、来源核查、查询有结果、已核实为空、无提供方、歧义、不可用或执行失败、超时及恢复用例。使用计划发布的同一份安装包在 Linux、WSL2 和 Dev Container 核对，记录新旧入口及候选摘要。另确认正式发布范围、合并及迁移各自是否获准。

- [ ] 关闭[对抗评审](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/adversarial-interface-review.md)中的阻断项；在最后确认入口、回执和旧实验过渡前，不先冻结 ABI。最终门禁纳入[任务 13](13-plugin-install-sources.md)的安装验证。任务 13 只依赖本任务的接口评审阶段，不等待最终门禁。

- [ ] 完成[任务 09](09-current-summary.md)的正式职责边界验收；旧回执继续独立查证和恢复。CLI 的只读查证不因插件未启用或运行入口调整而重跑旧操作。

### 可独立实施：进入 `run` 前不提供宿主操作

**范围：** 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/runner.py`，测试放在 `tests/integration/test_plugin_wasm_admission.py`。不改变包格式、安装来源、首次授权及正式 ABI 的名字；不全面禁止只操作模块自身内存的初始化。

- [ ] 用签名的无害测试包从真实 CLI 核对三种结果：入口不符合 `() -> i32` 时直接拒绝；初始化试图读取一段只读调用信息时不得进入任何宿主函数、返回已有 ABI 错误且没有业务效果；纯 Wasm 初始化和正常的 `run` 调用仍可工作。保留未触发路径不加载 Wasmtime 的回归。
- [ ] 使用已固定的 Wasmtime 模块导出类型在实例化前校验入口。所有导入继续经过同一包装器，包装器只在已开始执行合法 `run` 时提供宿主能力。不要为每条导入各写一个分支，也不为这一步增加 Wasm 解析依赖。
- [ ] 跑新的真实 CLI 测试和已有计数器、通知、关系查询、设置及不匹配请求回归；用相同候选包确认 ABI 错误不会被当作效果未确认，也不变更核心已确认结果。完成后核对源码、隔离证据以及正式接口剩余待定事项。

### 可独立实施：按编号查证一次批量写入

**入口：** `draft plugin metadata-receipt INVOCATION OPERATION --root WIKI --json`。当前切片验证已登记且允许核心 YAML 命令的 Wiki；不扩展旧格式根的正式插件支持。没有调用或恢复副作用。原实验调用回执暂留原入口。

**文件：** 在 `plugin_host/cli.py` 注册并分派新命令；在 `plugin_host/metadata_receipts.py` 增加 `read_metadata_receipt(wiki: Path, invocation: str, operation: str) -> dict[str, object]`。测试通过公开 CLI，使用隔离 Wiki、本机状态目录及旧候选包。

| 已核对的事实 | 返回 |
| --- | --- |
| 有归属匹配的调用及该批次，有终态记录 | 返回原操作编号、完整目标和整批状态；拒绝时仅增加有据可查的原因。 |
| 批次尚未结案，核心日志可核对到同一 Wiki、插件、调用、操作及目标 | 返回核心日志证明的整批结果，不写回。 |
| 有归属匹配的批次，终态证据不足 | 返回 `unconfirmed` 及 `insufficient_evidence`。 |
| 本 Wiki 没有对应调用或批次，或操作编号不匹配 | 报 `plugin.receipt_missing`，不附写入状态。 |
| 记录无法解读或与身份不一致 | 报 `plugin.state_invalid`，不视为缺失或未写入。 |

- [x] 安装旧候选包，在 YAML 隔离 Wiki 运行参考插件生成一笔已写入和一笔未确认的批次，记下原调用与操作编号。用旧 CLI 确认它没有新的批量查证入口。
- [x] 复用调用受理及字段批次的版本读取器，复用核心操作日志的归属核对。不通过插件登记、运行、维护或写入型恢复获取结论。缺失日志不能让未确认变成未写入。
- [x] 从新安装包执行同一查证，检查精确的成功、未确认、查不到 JSON，另验不匹配编号、不可读状态，比较页面及记录快照；查询无需运行时引擎。保持旧命令、自动调度、其他回执和正式发布门禁不变。

### 独立验收：按原编号恢复已中断的批量写入

**范围：** 用旧实验安装包在已登记的 YAML 隔离 Wiki 生成部分写入，由开发分支的候选包通过现有 `recover-metadata` 显式恢复；正常只读查证继续用 `metadata-receipt`。本步骤不冻结新的恢复命令、权限或返回格式。

- [x] 在 `tests/integration/test_plugin_metadata_receipt.py` 复用两页参考插件，在第一页已写、第二页未写时让旧进程结束。确认原操作编号、页头格式和两页字节状态；用新版查证得到未确认，文件无变化。
- [x] 在无后续改动的现场用原调用和操作编号恢复。两页正反字段完整，查询同一操作为 `updated`。再次恢复不重写文件；整个过程中不得加载 Wasmtime。
- [x] 另建独立的部分写入现场，在第二页追加新正文后显式恢复。观察原操作是否因证据不再匹配而被拒绝；拒绝时保留两页原样，不标记批次已完成。另用错误操作编号核对不会写入任何页面。若证据不足或行为与契约不符，记录现场并先对齐规格，不改变旧核心恢复契约。
- [x] 按原计划回归旧进程仍持有运行资格、没拿到写入许可、已回滚三个分支。云端同包验证只覆盖本步骤，不代表关闭正式门禁。

### 可独立实施：接通正式的批量写入恢复

**入口：** `draft plugin recover-metadata INVOCATION OPERATION --root WIKI --json`。不带实验参数时，只受理已登记且启用核心 YAML 命令的 Wiki；仍须按原批次确认身份与持久证据。带实验参数的旧调用保持原输出，不触发额外恢复。无需新增恢复机制或重启插件。

- [x] 调整 `plugin_host/cli.py` 的分派和根资格检查，复用已有 `recover_metadata` 的运行资格、原操作及文件状态核对。正式入口只返回指定批次的结果，和 `metadata-receipt` 共用批次结果的字段；错误返回 `error.code`，不得返回推测的写入状态。采用同一退出码规则。查证入口保持只读。
- [x] 用旧安装包生成已有一页落盘的记录，在新包直接调用没有实验参数的恢复命令。验已完成批次的 `operation_id`、完整 `targets` 与 `status`；两页按原批次补齐，重复恢复不再写。用后续正文编辑、错误操作编号、旧格式和未登记根对照拒绝；两页及已有回执须保持可查，并验证不加载 Wasmtime。
- [x] 回归实验调用的旧输出、原调用仍活跃、未开始写入、已回滚与只读查证。仅完成这条正式 CLI 入口，不冻结其他命令或 Wasm ABI。

### 可独立实施：统一正式插件的 Wiki 准入

**目标：** 维护、安装、运行、插件回执和自动调度只对已登记且启用 YAML 页头读写的 Wiki 开放。拒绝发生在读取插件登记、下载、启动 Wasmtime 或为通知保存记录之前。原普通 Wiki 的正文、链接、已确认关系与内置回收路径不由这次改动替换。原 `plugin handoff-receipt --experimental` 还承担内置回收凭据的只读查证；已登记旧格式 Wiki 保留这部分，只查核心证据，不查插件回执，也不受理插件的交接尝试编号。

- [x] 提取只依赖已核验根标记的共同资格判断，让命令分派、插件登记和核心调度复用。无根的 `--help` 与本地清单 `inspect` 不进入该门禁。保留尚未定版接口的实验选择参数，它不能替代根资格；本切片不冻结其 JSON 或 ABI。
- [x] 用同一实际安装包覆盖 YAML 正例；旧格式、未登记、候选根及 YAML 命令未启用的反例。显式拒绝不能创建插件状态，不运行插件；核心查询、写入、查证和恢复保持自身原有副作用。验证 YAML 中已登记有授权的自动处理器照常接收事件，旧格式的原有内置回收仍工作。
- [x] 将验证正式插件行为的历史测试迁到 YAML 现场，保留明确验证旧核心关系、正文、链接、回收和恢复的反例。不以删除原有覆盖换取通过；遇到 YAML 尚未支持的核心操作则单列缺口，不绕正式入口。

### 独立验收：卸载后只读查证旧派生页发布

**范围：** 不改命令或 JSON。让旧安装包实际发布派生页，并另造一笔文件已提交、归属尚未登记的操作。卸载插件后，用候选包的现有只读入口查证；正式输出另行评审。查证与重新启用、重新授权和恢复归属无关。

- [x] 在插件宿主集成测试中复用签名计数插件。旧包通过正常命令发布一页；另一隔离 Wiki 在核心保存页面之后、宿主记录归属之前结束旧进程。分别保留原调用 ID、操作 ID 和已保存内容。
- [x] 卸载后用候选包执行 `draft plugin receipt INVOCATION --root WIKI --experimental --json`。正常发布仍显示 `published`；第二笔同时显示效果 `unconfirmed` 和证据 `file_write_confirmed`，不能报告已完成发布。不存在的调用 ID 返回 `plugin.receipt_missing`，不附效果。
- [x] 禁止候选包加载 Wasmtime。核对查证前后派生页、核心操作记录、本机回执与授权均没有被修改。重复查证得到同样的结果。证据齐全不等于恢复权限，本步骤不启用插件，不改变 `recover-publication` 的受理条件。

### 可独立实施：安装、卸载和交接的只读输出

- [x] 按[管理和交接的查证结果](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/stable-interface-review.md#安装卸载和插件交接的查证结果)为 `install-receipt`、`uninstall-receipt` 和 `handoff-receipt` 接入不带实验参数的 JSON 投影。统一复用根准入和精简错误外壳；只改查证分派及返回，不改恢复、卸载、安装和交接逻辑。已有带实验参数的调用和旧格式内置回执不变。
- [x] 在 `test_plugin_install_sources.py` 比较已登记、仅固定来源、无记录的结果；验证读取不会下载包、不启用或授予权限。在 `test_plugin_uninstall_receipt.py` 用中断及重装的现场区分已移除、清理未完和过时清理；确认查证不清除新授权。
- [x] 在 `test_plugin_delegated_handoff.py` 用隔离回收站验证已确认、已接收待收尾、证据不足及尝试编号不匹配。正式查询不回落到内置回执；用旧回执用例证明兼容入口仍可用，两个入口都不启动 Wasm 或系统回收助手。
- [x] 构建同一候选包运行相关测试，记录 CLI 可观察结果和覆盖范围。此项不冻结写入命令、Wasmtime 导入或正式发布门禁。

### 可独立实施：调用总回执和派生页恢复

- [x] 在现有 `receipt` 和 `recover-publication` 开放正式 JSON 入口。总回执只装配结果，不改变查证证据、调用状态或持久记录；恢复继续复用同一归属登记流程，只投影指定的一项效果。用核心日志保存的实际写入摘要核对候选页面，不能以刚读到的页面摘要证明页面尚未变化。带实验参数的输出不变。
- [x] 用隔离安装包验证：运行未确认而发布已完成；文件已落盘但归属还未登记；同编号连续查询、恢复后再次查询、恢复下重复；错误编号与目标被后续编辑时不写入。旧包产生的回执继续可读；查询及恢复不加载 Wasmtime。
- [x] 对照批量及交接回执，验证三种效果类型、错误外壳及没有记录与证据不足的区别。跑涉及的安装包回归和类型检查；不调整创建、运行或其他恢复入口。

### 可独立实施：先核对能力查询的输出区间

- [x] 按[Wasm 调用约定](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/wasm-call-contract.md#调用约定)，在 `runner.py` 的 `capability_query` 中先核对输出范围，再进入只读能力转交。容量为 0 时也拒绝；已知没有空间时不消耗提供方的运行机会。非零且有效但装不下实际结果时，仍报缓冲不足，不返回部分 JSON。
- [x] 在隔离 Wiki 的签名插件集成测试用无效输出区间、零容量、有效但过小的容量和足够容量作对照。用宿主转交计数区分是否调用提供方，不改变授权、通知、文件或回执。保留实例化阶段的已有检查。
- [x] 从新旧安装包运行对照和相关回归。导入模块名称、包格式、安装及自动调度的正式门禁不在本切片切换。
