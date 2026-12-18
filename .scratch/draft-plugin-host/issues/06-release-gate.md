# 用发布包验收插件与 Wiki 操作

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 用同一候选发布包验收并记录支持范围。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 验收结果

已按[整体验收记录](../acceptance-2026-12-19.md)用同一候选包核对本任务。验收结论只涵盖所列平台、接口与实际用例。

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-human
Tracker-State: closed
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

阶段性证据见[阶段验收与评审入口](../review-2026-12-17.md)，不作为完整发布验收。先保存候选包 SHA-256 与对应开发提交，所有环境使用这些字节；所需环境暂时不可用时，保留该门禁未完成，并继续可实际执行的验收。只在同一候选包的必测行为和平台结果均核对完成后结束本计划。

### 在三个环境复用同一候选包

从开发提交构建一次 wheel，保存 SHA-256。在各环境的独立虚拟环境按锁文件安装依赖，再安装已核对摘要的 wheel。验证器以所装 Python 执行 CLI，并把候选 wheel 与实际加载的 `draft` 包逐文件比较；不从开发目录加载。旧关系对照使用独立安装的父版本，不把它计入候选包。三环境分别保存测试清单、结果、摘要与版本。

以发布门禁的公开 CLI 测试验收六类通知、普通 Markdown 及旧关系行为；用同一隔离解释器运行关系汇总、插件启停与缓存、字段批次恢复、域事件归并和系统回收的完整场景。各样本分别保留文件、回执与隔离系统回收站证据，不使用真实 Wiki 或用户系统回收站。早先阶段包的结果不带入本次门禁。

## 步骤与验收

- [x] 从同一份带摘要的候选安装包在干净环境跑计数器、关系、汇总和回收，不依赖业务插件的正式发布。确认六类核心通知、四组能力和管理入口都至少有一个正向用例。
- [x] 用候选版新建统一 YAML 页头的受管理 Wiki。复用任务 04 的同一份 Wiki：写 A/B 正反关系、受限查询、发布增强汇总，并独立核实无提供方的基础汇总和已启用提供方的失败状态。检查页面和插件字段，改状态并移页；分别核对正文、已标记的页头引用、普通备注及中断恢复结果。
- [x] 分别记录 Linux、WSL2 与 Dev Container 实测证据。系统回收适配器至少有获邀支持的平台上一次隔离成功；没有测试的平台不写成支持。
- [x] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_host_release.py -q`，以及 Draft AGENTS.md 的核心和适配层单元、非联网集成及静态检查。仅当同一候选包的整体验收通过，提交整体验收结论；主线合并、发布和现行规格同步分别等待相应授权。

## 普通 Markdown Wiki 操作

用与插件验收相同的候选制品，在没有 Draft marker 的隔离 Wiki 中运行 `draft wiki read`、`append`、`check` 和 `move`。准备一篇入口页和两篇相互链接的笔记；追加一段正文后移页，核对正文仍在、入链仍指向同一笔记，且 Draft 没有登记或改造 Wiki。这个验收不要求普通目录开放插件权限。
