# 验证六类变更通知与插件启停

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 让管理动作和每种核心通知经真实入口正确工作。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: needs-triage
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/lifecycle-and-handoff.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [从安装包运行首个第三方计数器](01-installed-counter.md)：等待其公开入口与整条验收条件通过。

## 文件

- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/registry.py`、`runner.py`、`cli.py`；新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/dispatch.py`：管理状态、归集通知、限时调度分开。
- 接入 `plugins/draft/skills/draft/scripts/runtime/src/draft/cli.py` 的确认结果与维护机会；用 `plugins/draft/skills/draft/scripts/runtime/src/draft/operation_facts.py`、`plugins/draft/skills/draft/scripts/runtime/src/draft/write_outcome.py` 的现有事实，不从文件恰好可见推导成功。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_lifecycle.py` 和 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_notices.py`。

## 接口与调用约定

`dispatch_confirmed(wiki: Path, write: ConfirmedWrite) -> DispatchOutcome`。输入是一笔已确认的写入标识和六类变更事实；无写、未确认或预演没有这个输入。维护机会是独立入口，不构造虚假的写入。相同 Wiki、相同插件只运行一份。生命周期管理及发现均为 Agent 入口。

## 步骤与验收

- [ ] 参数化测试页面新增、更新、移动、回收、恢复和链接变更；复合写入给同一插件一次，只交给它订阅且获准的通知。查询、无变化、预演、未确认不发页面变更通知。
- [ ] 覆盖确认后释放核心写锁再启动插件；忙碌和超时后下次按现状补办。插件结果缺失不覆盖正文成功；禁止正文失败触发假成功。
- [ ] 用两个隔离根验证设置可复制、本机启用和授权不复制；停用后显式重启沿用仍有效的授权，卸载后重装必须重授。卸载只清明示归属且可重建的缓存；验证设置、派生页、回执不变。
- [ ] 实现登记、调度及超时结果，分别执行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_lifecycle.py -q` 和 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_notices.py -q`。记录测试所用根和真实终端入口，提交。
