# 按能力查询关系并生成汇总

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 通过参考关系插件和参考汇总插件验证可选依赖、查询结果的来源核验以及相关事件处理。关系查询是通用能力的一个只读使用场景，不交付关系或汇总业务插件成品。

**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [通用插件能力](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/capabilities.md) · [插件依赖](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/dependencies.md) · [能力分发](../../../plugins/draft/docs/proposals/plugin-host-interface/design/dispatch.md#插件依赖与能力的分发) · [派生页发布](../../../plugins/draft/docs/proposals/plugin-host-interface/design/data-operations.md#派生页发布)

Status: needs-info
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/capabilities.md
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/dependencies.md
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/events.md
  - plugins/draft/docs/proposals/plugin-host-interface/specs/pages/publication.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [验证六类变更通知与插件启停](02-lifecycle-notices.md)：确认公共通知入口。
- [一次写入两页插件字段](03-metadata-batch.md)：确认真实关系字段批量写入。
- [通用插件能力与依赖](15-plugin-capabilities-and-dependencies.md)：复用能力发现、选择、运行时分发、授权及查证契约。

通知汇聚中同一订阅者与事件生产者的调度顺序及失败处理依[事件规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/events.md)待确认完整规则。

## 实施与验收

参考夹具位于既有运行时测试树 `tests/fixtures/plugin_host/relations/` 和 `summary/`。关系数据、查询条件、汇总输出使用同一隔离 YAML Wiki 中的真实页面，所有插件通过公开签名包、清单、管理与调用入口工作。

- [ ] 在两个页面中通过通用字段更新能力写入正反记录，再调用关系查询能力。分别核实确有关系、已核实但无匹配数据、没有可用提供方、提供方失败、提供方歧义；无可用可选依赖时可生成基础结果，不能把查询失败解释为没有关系。
- [ ] 通过真实公开能力查询验证读取范围：例如调用者只可读公共目录、提供方可读公共和私有目录；提供方在此调用中只可读取交集。交换两者的授权再验。
- [ ] 在查询成功后分别改变来源事实、实际提供方选择、授权与无关正文，检查派生页发布结果是否符合来源核验规则。提供方缓存有依据且未失效方可使用；缓存失效不能以旧值发布。
- [ ] 在一次核心写入后让关系参考插件核实实际变化并产生事件，验证汇总参考插件收到匹配的核心及域通知；无变化不伪造事件，失败或超时不改报核心结果。重复触发按最终事件契约检查。
- [ ] 构建独立签名参考插件，在干净环境对上述场景运行真实 CLI/Wasm 集成验证；同一制品供任务 06 门禁。保存对应提交、制品及验收证据。

## Comments

2026-12-17 Linux 静态发现与选择切片已完成独立验收（57 项），核心和已有插件集成回归另有通过证据。该证据只适用于当时的签名清单、授权和静态接口；新通用能力的实际调用尚待验证。

历史单层查询接口与旧候选实测步骤见[固定版本任务记录](https://github.com/CLD1994/agent-plugins/blob/869290388ddbe493f3a23e4c5215867ad6806fdd/.scratch/draft-plugin-host/issues/04-relation-query.md)。当前能力接口及验收以任务 15 和目标规格为准。
