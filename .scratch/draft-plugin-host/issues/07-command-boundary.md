# 固定整条 Draft 命令的授权与时间预算

> **给负责执行本计划的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 同一个 Draft 进程处理一条命令时，所有由它触发的插件使用同一份授权；外部配置更新只改变下一次命令。前置处理、能力调用和自动维护消耗同一命令的限时预算。

**架构：** 从 CLI 已选择的 Wiki 读取一次登记和授权，为本次命令创建快照。核心照常确认保存；调度器启动插件、转交跨插件查询、处理后续通知与补办时使用本次快照和剩余时间。

**参考：** [实施计划](../map.md) · [授权与调用记录](../../../plugins/draft/docs/proposals/plugin-host-interface/design/wiki-context.md#命令快照与配置变更) · [复查证据](https://github.com/CLD1994/agent-plugins/blob/db7ada0c5105f8e45e1b600778c9281b103a136c/.scratch/draft-plugin-host/review-proposal-conformance-2026-12-19.md)

## 全局约束

遵循[路线图](../map.md#全局约束)。不扩大单个插件授权，不加载未匹配的 Wasm，不把退出或超时当成外部动作未发生的证明。

---

Status: ready-for-agent
Tracker-State: open

## 文件与接口

- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/cli.py`、`src/draft/plugin_host/cli.py`、`src/draft/plugin_host/service.py` 与 `src/draft/plugin_host/registry.py`。下列缩写路径均相对运行时目录。
- 新建 `src/draft/plugin_host/command_scope.py`，提供只读 `CommandSnapshot`：包含 Wiki、已核验插件及当时授权、字段批次上限。CLI 明确地把快照交给每个调度入口；插件不能自行提供或修改快照。
- 前置处理、能力调用、通知调度、跟进写入和补办共用一份绝对单调时钟截止时间；服务在开始每次调用前检查它，并将其传给宿主。跨插件调用沿用发起者截止时间，辅助进程只等待剩余时间。预演进入无副作用的前置处理，不进入后置或维护调度；帮助、只读查回执不运行插件。
- 谨慎区分冻结的执行资格与发布所依赖的实际数据：来源事实和归属仍在提交时核对。不能因为启动时授权有效就发布已经过期的来源。

## 验收

- [ ] 用旧安装包建立两个已启用、订阅同类页面变化的处理器。让第一个启动后暂停，在放行之前保存第二个处理器的缩权配置。旧版第二个处理器使用新配置；新版在这条命令中仍履行旧授权，一条新命令才按缩权后的范围执行。另验扩大授权同样不能影响已启动命令。已有“正在执行的第一个处理器”测试保留。
- [ ] 两个独立处理器共享总预算。以测试时钟或故障替身让第一个用完总预算，第二个不加载、不执行、不消费待办，当前核心保存返回成功。下一条合格命令按届时现状补办。另分别覆盖后续写入、旧待办和查询已有待办。
- [ ] 预演上下文与间接调用共享授权快照、剩余预算和阶段约束；对照正常写入、前置拒绝、预算耗尽、无匹配前置处理器、不允许的副作用。预演不产生持久操作记录、不启动后置和补办；阶段接入及可见结果由任务 12 验收。
- [ ] 冷安装候选包运行 `pytest tests/integration/test_plugin_command_boundary.py tests/integration/test_plugin_maintenance.py -q`，保存旧包为何失败和新包公开结果，然后提交。
