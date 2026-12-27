# 显式刷新结论并核实发布效果

> **给负责执行本计划的 Agent：** 逐项落实。用复选框跟踪验收。

**目标：** Agent 通过显式插件命令更新结论，使用独立文件读取和写入回执确认结果。

**架构：** 复用现有 `invoke` 和 `receipt`。宿主负责运行、来源核验和提交；Agent 负责用 shell 读本文档引用的输出路径。

**参考：** [派生页发布](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/pages/publication.md) · [数据操作](../../../plugins/draft/docs/proposals/plugin-host-interface/design/data-operations.md#派生页发布) · [发布与恢复](../../../plugins/draft/docs/proposals/plugin-host-interface/design/recovery.md#派生页的归属恢复) · [汇总规格](../../../plugins/draft/docs/proposals/reactive-conclusions/specs/conclusions-refresh.md)

## 全局约束

沿用[实施计划](../map.md#全局约束)。保留旧实验回执及独立恢复。既有合格查询触发回收不变，预演、`draft check` 和 shell 直读不触发。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/specs/pages/publication.md
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/receipts.md
  - plugins/draft/docs/proposals/reactive-conclusions/specs/conclusions-refresh.md
Parent: .scratch/draft-plugin-host/map.md

**改动入口：** `src/draft/plugin_host/cli.py`、其公开 CLI 测试与汇总参考插件的集成测试；保留发布来源核验及回执恢复使用的内部代码。

- [ ] 先写安装包对照：读已存在的两份 Markdown 不启动插件；显式调用汇总入口会发布指定输出，并用 `effects` 及 `receipt` 确认结果。调用返回结构化写入效果，不返回正文；读取已确认文件由 shell 完成。
- [ ] 保持显式调用、查回执、恢复各自独立。签名插件正常发布、有作用后失败、来源改变拒绝写入、关系提供方失败或恢复、回执写入中断分别沿真实调用检查。已发布结果不能因插件随后失败而丢失或被静默撤销。
- [ ] 核对已有查询回收触发、预演与检查限制；对同一已到期测试项分别验查询触发和 shell 直读不触发。
- [ ] 检查历史实验发布和回收回执是否可独立查证及恢复。暂不删除历史记录，不将旧结果当作新调用回执。最终验收见[任务 12](12-stable-interface-review.md)。
