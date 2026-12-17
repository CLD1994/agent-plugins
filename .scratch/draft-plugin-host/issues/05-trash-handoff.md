# 单条系统回收与丢失回执查证

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 让隔离样本通过真实系统回收并可在丢失响应后查证。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-agent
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

## 步骤与验收

- [ ] 用临时条目确认真实适配器成功交接；无授权、任意路径及平台无法确认能力一律不发起。普通页面移入 Draft 自管回收站仍不需要插件。
- [ ] 注入「可交接记录前」「可能交接后」「结果落盘后」三个断点。分别核对未发生、未确认、已确认；重启后只读查证不重发。不要用终止辅助进程的结果替代外部回执。
- [ ] 在隔离库验证已有内置交接与参考插件不同时处理同一条记录；对可能重叠的路由不能证明互斥时不启用参考链路。保持现行到期、恢复与清理规则不变。
- [ ] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_handoff.py -q`。替身用于控制故障时点；记录实际成功交接的系统、适配器和独立读回。真实用户文件不参与；提交。

## Comments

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
