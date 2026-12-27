# 安装与卸载边界修复实现计划

> **给负责执行本计划的 Agent：** 用复选框逐项验收，通过真实 CLI 核对持久状态。

**目标：** 使安装只提交到已选 Wiki，所有替换核对获准的旧包；卸载提交后可查证和补做清理；远端获取受到资源预算限制。

**架构：** 选定 Wiki 身份贯穿安装与登记，SQLite 事务用于已有登记及操作回执，本机授权仍为按 Wiki 的配置。暂存获取不操作登记，正式冻结单独沿任务 12 验收。

**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [安装设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design/installation.md) · [Wiki 上下文](../../../plugins/draft/docs/proposals/plugin-host-interface/design/wiki-context.md) · [恢复设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design/recovery.md)

## 全局约束

沿用[全局约束](../map.md#全局约束)。不接任正式入口或 ABI 的兼容和命名决策；不发布、不迁移、不切换现用版。对照采用普通测试包与可控协作中断，不构造攻击样本。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/installation.md
Parent: .scratch/draft-plugin-host/map.md

### 14A：把安装绑定到原目标与获准旧版本

**文件：** 插件宿主 `installation.py`、`registry.py` 的安装入口，`test_plugin_install_sources.py` 与既有升级契约测试。

- [ ] 从请求到提交传递原 Wiki 身份，先复核再提交，并始终使用原身份绑定登记及回执。改变身份不写入另一库；在两个正常隔离 Wiki 上用一次正常的目录切换检查这一领域判断。
- [ ] 三种来源显式升级必须给出 `--expect-installed`。在登记事务内验证当前旧摘要，幂等同包和原回执保持。用两份已签名的新版本对照同一旧摘要，第一笔可更新，第二笔拒绝且保持第一笔。

### 14B：让卸载可查证并只向前补完

**文件：** `registry.py`、`grant_files.py`、`cli.py`，新增独立卸载测试；授权配置继续留文件。

- [ ] 支持 `uninstall ID [--uninstall-id ID32]`、只读 `uninstall-receipt ID32` 与 `recover-uninstall ID32`。不传 ID 的旧形式仍可用并返回生成 ID。登记已移除与授权文件待清理应能区分；已移除登记永远阻止后续调用，不恢复旧授权。
- [ ] 同一事务记录卸载事实并移除登记。独立清理必须确认请求仍对应已移除的这一代；后续安装或另一代卸载出现时，不触及新一代授权。查证不会重跑卸载、启动 Wasm 或清理；恢复不重复删除插件登记。验证提交前中断、提交后未清理、中断重试、另一次安装、重复 ID 的查证与恢复。保留设置、派生页和历史效果回执。

### 14C：约束来源获取并复查

**文件：** `install_sources.py` 与来源调用的时间预算接入点，独立普通来源测试。

- [ ] Git 取包在该次命令的独立暂存区，监测暂存大小、子进程输出与总时间；失败停止相关子进程并清理。npm 继承同一获取截止时间及现有两个体积上限。未曾提交时无授权或登记副作用，已固定的请求身份保留。
- [ ] 使用正常的小包、真实普通超限文件和可控慢读取验证接受、超限拒绝、清理及不写登记；复查回执和复用原 ID。运行安装包专项、既有管理及回执回归和核心测试；注明真实环境、未验领域和候选摘要。
