# 单条系统回收与丢失回执查证

本任务记录既有隔离候选的验证步骤，具体回收接口及输出不是公共宿主的目标契约。等待[公共操作机制及结果的决定](../../../plugins/draft/docs/discussions/plugin-architecture/plugin-architecture.md#公共接口与调用结果的职责2026-12-25)后，重新确定哪些步骤用于最终验收；本阶段不据此继续开发业务专用接口。

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 让隔离样本通过真实系统回收并可在丢失响应后查证。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: needs-info
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/authority-and-projections.md
  - plugins/draft/docs/spec/runtime/lifecycle-and-handoff.md
  - plugins/draft/docs/spec/runtime/recovery.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [验证六类变更通知与插件启停](02-lifecycle-notices.md)：等待其公开入口与整条验收条件通过。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/handoff.py` 与 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/handoff_worker.py`：授权、回执与单项辅助进程分离。复用 `plugins/draft/skills/draft/scripts/runtime/src/draft/trash_lifecycle.py`、`plugins/draft/skills/draft/scripts/runtime/src/draft/trash_package.py` 已有状态和包证据，不能同时走旧内置路径和插件路径。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_handoff.py` 和 `plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/trash/`。

## 接口与调用约定

`request_handoff(ctx: InvocationContext, item: TrashItemRef) -> EffectOutcome` 一次只接受受授权的回收项引用；`inspect_effect(wiki: Path, key: EffectLookup) -> EffectOutcome` 是 Agent 只读入口，不启动插件、辅助进程或恢复。交接尝试必须在允许辅助进程发送之前留下可恢复记录；请求方不必先收到最终回复才具备查找依据。

## 已授权的独立适配器验证

本切片只核验现有 Linux 系统回收适配器，不解除上面的整项依赖，也不启用插件交接路径。
新增 `tests/integration/test_plugin_handoff_adapter.py`，通过真实 CLI 的现有维护入口触发
默认 Send2Trash 适配器。使用现有核心回收接口的 `now` 参数准备到期样本；不改期限规则。
进程启动前设置独立 `XDG_DATA_HOME` 和 `XDG_STATE_HOME`，先核对实际后端为
`send2trash.plat_other`、源与 home 位于同一设备，再允许系统交接；不满足时不接触系统回收站。

- [x] 一份到期包真实进入隔离的 Freedesktop Trash，另一份未到期包保持不变；独立读取
  `.trashinfo` 的原路径、日期和接收目录全部文件字节，已有同名回收内容保持不变。
- [x] 损坏的到期包经真实 CLI 拒绝，隔离系统回收站零变化，保留损坏现场。
- [x] 交接及核心结果已经确认但 CLI 回复丢失时，新进程只读核验并显式恢复、重复调用，
  系统回收站不增加第二份；不能以该场景代替“交接可能发生但结果未保存”的验收。

插件授权、单项受控辅助进程、三种断点的插件回执和旧路径互斥仍由下面的整项验收负责。

## 当前独立实施：旧路径的只读交接查证

基线 `f649ecd766589c8854cda364664acac8e052a891`。当前旧路径的
`advance_trash_lifecycle` 和 `recover_interrupted_operations` 只消费自身 journal，
不识别插件认领；`with_handoff_failure` 覆盖同一项的错误记录，日志没有独立 attempt
序号。[运行时目标规格](../../../plugins/draft/docs/spec/runtime/lifecycle-and-handoff.md)
要求外部交接期间持根锁，而[插件技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md#运行隔离)
要求等待期间不持 Wiki 写锁。
现有代码不能证明释放锁后的跨路径互斥，因此本切片不增加交接入口、不启动辅助进程，
也不改变旧库的期限、恢复、重试或清理策略。后续须先确定共同的单项认领与结果提交 owner，
并覆盖旧自动入口、旧恢复和插件入口，才能启用新路径。

先让 Agent 用**触发旧维护前已知的回收条目 ID** 查证现有记录：

- 新建 `plugin_host/handoff_receipts.py`：
  `inspect_builtin_handoff(wiki: Path, trash_id: str, expected: HandoffLookup | None) -> HandoffReceipt`。
  复用现有 journal 解析、合法转换、包授权和只读包验证，不发布或恢复 journal。
- `plugin_host/cli.py` 增加实验管理入口
  `draft plugin handoff-receipt TRASH_ID --root WIKI --experimental [--expect JSON]`。
  初次查证返回含 Wiki 身份、条目 ID、清单摘要和 payload 摘要的 `lookup`；调用方可在触发
  旧维护前保存它。后续传回 `--expect` 时核对全部绑定，不依赖可能丢失的维护命令回复。
- 结果明确标记为 `builtin_item`，只陈述该条目当前可核验的内置交接状态，不伪装成某次插件
  调用或某个 attempt 的回执。旧日志不能恢复完整尝试历史，也不能证明“实际已发出”。
- 新建 `tests/integration/test_plugin_handoff_receipts.py`；把现有适配器场景的隔离准备、
  CLI 和独立读回提取到 `handoff_support.py`，供两组测试共用。断点只在测试子进程注入。

| 当前可核验依据 | 查证结果 |
| --- | --- |
| 保留阶段，包有效，无待发布日志或交接错误记录 | `not_started`：截至该快照尚未进入内置交接；不是以后不交接的承诺。 |
| 意图已记录、适配器报错、成功阶段尚未完整收尾，或存在合法待发布日志 | `unconfirmed`；不根据进程退出、文件移走或错误类型推断外部结果。 |
| 完整 `completed` / `system_trash` 记录，无该项锁或待发布日志 | `confirmed`：既有核心协议已完成交接确认及收尾。 |
| 过期清理记录 | `unconfirmed`：清理不证明系统回收成功。 |
| 合法的创建中、回滚或已恢复阶段，本切片尚无对应交接结论 | `plugin.handoff_receipt_unavailable`，不当作损坏或成功。 |
| 记录缺失、损坏、不是 Trash、查找依据不匹配或读取期间改变 | 明确错误，保留全部现场，不把缺失当作未发生。 |

查询只读取指定条目的证据与根身份。即使需要恢复，也不获取写锁、不启动 Wasm、外部
适配器、子进程、维护或重试。新提供方路径的逐次回执、短时辅助进程与平台能力拒绝仍待
后续接入；独立只读查证不能替代下面的完整验收，也不声称补齐运行时目标规格的
`authorized` / `prepared` / `accepted` / `unknown` 和独立 attempt 协议。

### 先统一旧入口和插件入口的认领

先复用隔离 Linux 适配器，在真实投递前暂停；验证此时另一个普通写入如何被旧 Wiki 锁拒绝。该用例是旧行为的对照，不是插件链路的通过凭据。

1. 在 `trash_lifecycle.py` 和 `operations.py` 定义共用的单条交接状态。保持既有默认根调用不变；启用新路径的根先在短 Wiki 写锁内校验包、恢复窗和既有认领，持久记录唯一尝试 ID，再释放 Wiki 写锁。等待辅助进程期间，普通写入不必等待，但旧维护、旧恢复和插件路径必须同时尊重这份认领。不能把「已保留」或现有的「记录过失败」借作「已允许投递」的标记。
2. 让 `handoff_worker.py` 接受宿主交付的单条已认领操作及包摘要，不接收插件指定的路径。主进程把超时、丢失回复和已知结果分开；仅在确认同一尝试、校验当前状态与归属后，补记效果或维持未确认。持久认领不以进程锁消失为可重试依据。
3. 把上述接到前置 C 的三断点与双入口验证。同一候选环境暂停系统适配器，验普通页面写入能完成、另一消费者不能投递同一项。测试成功前不向真实插件开放交接入口。

## 步骤与验收

- [ ] 用临时条目确认真实适配器成功交接；无授权、任意路径及平台无法确认能力一律不发起。普通页面移入 Draft 自管回收站仍不需要插件。
- [ ] 注入「可交接记录前」「可能交接后」「结果落盘后」三个断点。分别核对未发生、未确认、已确认；重启后只读查证不重发。不要用终止辅助进程的结果替代外部回执。
- [ ] 在隔离库验证已有内置交接与参考插件不同时处理同一条记录；对可能重叠的路由不能证明互斥时不启用参考链路。保持现行到期、恢复与清理规则不变。
- [ ] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_handoff.py -q`。替身用于控制故障时点；记录实际成功交接的系统、适配器和独立读回。真实用户文件不参与；提交。

## Comments

2026-12-17（UTC）：从 `f649ecd766589c8854cda364664acac8e052a891` 继续，按“互斥未证明时
只做查证”的授权交付上述实验入口。Cloud Linux x86_64 / Python 3.12.14 /
Send2Trash 2.1.0；查证阶段不加载 Wasmtime。样本在登记的临时 Wiki 内，系统回收使用
独立 `XDG_DATA_HOME`，本机插件状态使用独立 `XDG_STATE_HOME`。

新增 22 项 CLI 集成用例和 27 项纯解析用例。调用方在旧维护命令前保存 `lookup`，分别在
意图写入前、待发布意图、适配器前后、成功记录后、完成日志可见但尚未耐久，以及回复
输出时终止进程。新进程用原依据重复查证，返回未进入、未确认或已确认；已接收的包通过
独立读取 `.trashinfo` 和完整字节核验。即使系统已接收包，适配器随后报错、或旧策略完成
过期清理，查证也保持未确认。它不把这些结果解释成失败无副作用或成功交接。

另核对复制 Wiki、换条目或摘要不匹配，读取期间推进，损坏和符号链接证据，以及合法的
未完成创建和已恢复状态。所有查询均保留现场；测试在查询进程禁止 Wasm、子进程、写锁、
日志发布、维护、恢复和外部适配器。合法待发布记录不能掩盖当前记录自身的语义错误。

在运行时项目目录使用 `UV_CACHE_DIR=/workspace/.cache/uv uv run --locked` 执行：

- `pytest tests/unit -q`：1,109 项及 2 个子测试通过。
- `pytest tests/integration/test_plugin_handoff_receipts.py tests/unit/test_plugin_handoff_receipts.py -q`：
  49 项通过；上面的单元总数已含其中 27 项，不重复计数。
- 共用隔离准备后的 `test_plugin_handoff_adapter.py` 原 3 项通过，没有跳过。
- 插件计数、清单、启停、通知、维护、设置、多页边界、能力发现，以及
  `test_trash_lifecycle.py`、`test_trash_package.py`：266 项通过。复核命令如下。
- `pytest tests/integration/test_plugin_distribution.py -q`：1 项通过。重新构建的 wheel
  经独立冷 uv 缓存安装，在无源码工作树的目录完成真实 Wasm 计数链路，并查证和重复查证
  新回收条目。Wasmtime 51.0.0 用于既有计数验收，不代表 Wasm 回收交接已接通。

```bash
uv run --locked pytest \
  tests/integration/test_plugin_{counter,manifest,lifecycle,notices,maintenance,settings,metadata_boundary,capabilities}.py \
  tests/integration/test_trash_{lifecycle,package}.py -q
```

本次修改的 8 个 Python 文件均通过 Ruff、格式检查和 Pyright（0 errors / 0 warnings）。
未重复整个核心集成树、适配层、其他平台或任务 06 发布门禁；完整插件交接仍受正文中的
互斥与锁契约缺口阻断，辅助进程、逐次回执、平台拒绝和 Wasm 授权交接未交付。

2026-12-17（UTC）：以 `d1a0903f41eaa991f50ed4c6369f7a81259a9d58` 为基线，按后续授权
独立验证回收适配器，未改变整项依赖和生产路径。Cloud Linux x86_64 / Python 3.12.14 /
Send2Trash 2.1.0 实际选中 `send2trash.plat_other`。三个新增场景通过、没有跳过；CLI
真实调用默认适配器，把到期包的一次性副本移入隔离 Trash，独立读回 `.trashinfo` 与
完整接收字节。另一个仍在恢复期的包、已有同名回收目录保持不变。已确认后的回复丢失
通过输出边界终止真实进程制造，新进程 Check、恢复与重复调用没有重复交接。

损坏 payload 时 CLI 返回退出码 2 与 `trash.package_corrupt`；系统回收站没有变化，
原文件和记录字节保持不变，根保留该操作的锁等待恢复。该事实没有被解释为零持久副作用。

在运行时项目目录执行
`uv run --locked pytest tests/integration/test_plugin_handoff_adapter.py tests/integration/test_trash_lifecycle.py tests/integration/test_trash_package.py -q`，
141 项通过。新增测试文件通过 Ruff、格式检查和 Pyright（0 errors / 0 warnings）。
未重复全量核心、适配层、冷安装或其他平台测试。

此证据只确认当前 Linux 适配器及既有确认结果的收尾。当前 `_default_handoff` 仍在
调用进程内同步执行；本切片未交付受控辅助进程、Wasm 授权入口、可查证的插件动作回执，
也未验证可能已交接但结果未保存、超时、其他回收后端或插件与旧路径互斥。继续接入时
仍须由原任务证明单条交接的授权、确认与恢复归属，不能直接让两条路径消费同一回收包。

样本准备另暴露了现有页面创建限制：在新隔离根执行
`create 'pages/回收 %.md' --title '回收 %.md' --status pending` 返回
`operation.validation_failed`，details 包含 `parent.navigation_missing`，尚未进入系统交接。
该问题不在本切片修复；验收使用普通页面名，但 Wiki 根路径保留空格、中文和 `%`，
因此仍覆盖回收记录中的路径编码与独立解码。后续修正应核对页面创建的导航链接编码和
页面图读取是否一致，并通过真实 create / Check 回归。
