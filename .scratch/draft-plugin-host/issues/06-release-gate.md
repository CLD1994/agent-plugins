# 用发布包验收新 Wiki 和既有 Wiki

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 用同一候选发布包验收并记录支持范围。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/runtime/interface.md
  - plugins/draft/docs/spec/runtime/lifecycle-and-handoff.md
  - plugins/draft/docs/spec/runtime/recovery.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [从安装包运行首个第三方计数器](01-installed-counter.md)：等待其公开入口与整条验收条件通过。
- [验证六类变更通知与插件启停](02-lifecycle-notices.md)：等待其公开入口与整条验收条件通过。
- [一次写入两页插件字段](03-metadata-batch.md)：等待其公开入口与整条验收条件通过。
- [按能力查询关系并生成汇总](04-relation-query.md)：等待其公开入口与整条验收条件通过。
- [单条系统回收与丢失回执查证](05-trash-handoff.md)：等待其公开入口与整条验收条件通过。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_host_release.py`：从计划发布的安装包端到端执行，不能用开发目录导入替代。
- 复用 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_distribution_smoke.py` 的隔离安装方式；修改 `plugins/draft/skills/draft/SKILL.md` 仅说明本次真实可用入口，避免提前写成现行行为。

## 接口与调用约定

只使用 01–05 的公开 CLI、清单及已发布的能力接口。记录同一个安装包的摘要、Python/Wasmtime 版本、操作系统、测试输入及各分支的机器结果；不从分项测试数量判断已经可以发布。

## 已授权的阶段兼容验收

以 `5b83c69b05d45eb4807a5cb6410bb29b043f23b9` 为基线，仅独立验收已有可运行路径，
不解除上述完整交付依赖，也不批准发布。测试共享一次构建的 wheel 和一次冷安装环境；
各场景的 Wiki、本机授权与临时数据分开。旧版固定为计划提交
`50b91274c705a818c13514d703a1db5b966547f6`，只导出其源文件构建，不切换实施分支。

- 新建 `tests/integration/distribution_support.py`，修改既有 `conftest.py`：共享安装制品、
  外部工作目录中的 CLI、版本与 SHA-256 核验。既有 `test_plugin_distribution.py`
  改用该制品，保留已有计数器、设置、能力发现与回执验收。
- 新建 `tests/integration/test_plugin_host_release.py`：同一候选制品验证六类通知，
  普通 Markdown 的查找、读取、追加、检查、入链、移页和中断恢复；明确核对正文与链接字节、
  不生成登记 marker。旧版建根和关系后复制样本，让旧版与候选各跑相同关系操作，比较输出与字节，
  候选侧插件停用且不迁移。
- 验收记录维护在本计划下，关联可复验命令、制品摘要、回归与静态诊断比较，以及
  YAML 根协议、跨插件查询依据、回收认领与辅助进程锁责任的三个独立评审场景。

## 步骤与验收

- [ ] 从同一份带摘要的候选安装包在干净环境跑计数器、关系、汇总和回收，不依赖业务插件的正式发布。确认六类核心通知、四组能力和管理入口都至少有一个正向用例。
- [ ] 回滚到旧版本准备已有正式关系的 Wiki 快照，再升级到候选版。不开参考插件或迁移，重复关系查询、修改、检查、移页和结论；比较机器结果与实际字节，旧格式仍可用且没有自动改写。
- [ ] 分别记录 Linux、WSL2 与 Dev Container 实测证据。系统回收适配器至少有获邀支持的平台上一次隔离成功；没有测试的平台不写成支持。
- [ ] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_host_release.py -q`，以及 Draft AGENTS.md 的核心和适配层单元、非联网集成及静态检查。仅当包和旧根兼容证据都通过，提交整体验收结论；主线合并、发布和现行规格同步分别等待相应授权。

## 普通 Markdown Wiki 兼容性

用与插件验收相同的候选制品，在没有 Draft marker 的隔离 Wiki 中运行 `draft wiki read`、`append`、`check` 和 `move`。准备一篇入口页和两篇相互链接的笔记；追加一段正文后移页，核对正文仍在、入链仍指向同一笔记，且 Draft 没有登记或改造 Wiki。这个验收不要求普通目录开放插件权限，也不能替代正式根的关系兼容性测试。

## Comments

2026-12-17 UTC：已完成上述独立阶段验收。四个场景共用同一实际 wheel，覆盖已有实验
入口、六类通知、普通 Markdown 字节和恢复，以及从计划提交建立的旧关系 Wiki。
制品摘要、可复验命令、核心／适配层回归、既有静态诊断和三项待决问题统一保存在
[阶段验收与评审入口](../review-2026-12-17.md)。全量回归暴露了上一提交的回执枚举与
页面状态词汇检查冲突；仅修正测试的精确归属识别并补反例，未修改运行时编码。
本任务的完整验收项保持未勾选，不能把阶段结果视为发布批准。
