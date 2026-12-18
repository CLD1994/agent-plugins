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
- [ ] 通过评审后再形成实施任务。以同一包验收：已登记 YAML 正向；已登记旧格式、候选或未登记根反向。显式拒绝不写插件状态；旧根核心写入、查询和恢复不启动插件。帮助、查证及预演各自保持无插件副作用。
- [ ] 对照现有两页字段、来源核查、查询有结果、已核实为空、无提供方、歧义、不可用或执行失败、超时及恢复用例。使用计划发布的同一份安装包在 Linux、WSL2 和 Dev Container 核对，记录新旧入口及候选摘要。另确认正式发布范围、合并及迁移各自是否获准。

- [ ] 关闭[对抗评审](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/adversarial-interface-review.md)中的阻断项；在最后确认入口、回执和旧实验过渡前，不先冻结 ABI。最终门禁纳入[任务 13](13-plugin-install-sources.md)的安装验证。任务 13 只依赖本任务的接口评审阶段，不等待最终门禁。
