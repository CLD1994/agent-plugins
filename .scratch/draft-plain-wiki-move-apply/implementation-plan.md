# 可恢复移页实现计划

> **给负责执行本计划的 Agent：** 逐项落实。使用复选框跟踪各步骤。

**目标：**在临时普通 Wiki 上通过真实 CLI 的应用与中断恢复验收。

**架构：**沿用只读预演计算业务改写；独立写回模块保存操作证据并可重复执行同一个写回流程。不进入受管 Draft 的事务入口。

**参考：**[提案](../../plugins/draft/docs/proposals/plain-wiki-move-apply/proposal.md) · [设计](../../plugins/draft/docs/proposals/plain-wiki-move-apply/design.md) · [目标规格](../../plugins/draft/docs/proposals/plain-wiki-move-apply/specs/recoverable-move.md)

## 全局约束

- 保留旧正文到最后一次核验；不覆盖外来目标。
- 初版限 Linux 本地文件系统、现有目标目录、无其他写入工具。
- 不对真实 Wiki、主线或外部环境执行测试。

## 任务 1：接通单次应用

**文件：**Draft runtime 的 `src/draft/wiki_move.py` 提供读取规划；新增 `src/draft/wiki_move_apply.py` 负责记录和写入；在 `src/draft/cli.py` 与 `src/draft/cli_results.py` 接入；新增 `tests/integration/test_wiki_move_apply.py`。

**接口：**`apply_move(root: Path, source: str, destination: str) -> WikiMoveOutcome`；`draft wiki move ROOT SOURCE DESTINATION`。结构化结果区分完成、无待恢复操作和阻碍，提供与阻碍相关的可核路径。不新增隐式应用选项。

- [ ] 写独立暂存、锁、目标发布与状态读取测试，含目标已被占用时不覆盖。
- [ ] 覆盖最新预演计算出的入链、出链及新增加的入链，精确验证内容与目标。
- [ ] 验证不支持的平台、目标目录不存在、读取失败、根外路径和文件冲突不会改变业务文件。

## 任务 2：接通恢复并验证进程退出

**接口：**同写回模块提供 `recover_move(root: Path) -> WikiMoveOutcome`；`draft wiki move-recover ROOT`。应用入口发现旧操作时提示显式恢复。

- [ ] 把恢复状态判断写成独立测试，覆盖缺证据、语义冲突与已完成未清理。
- [ ] 加真实子进程验收：可靠事件信号通知测试进程到达阶段，再强制终止；新进程恢复。不用定时等待模拟故障。
- [ ] 在首次进程退出后、恢复前建立一篇未记录的 Markdown，把链接指向原稿；恢复应报告新路径、保留原稿和记录，而且不继续改写其他正文。对照组只建立无关文件，恢复照常完成。
- [ ] 在恢复中重新注入退出，验收目标一致、二次恢复无业务变化；若发现人工编辑，验证此次恢复没有继续改其他文件。
- [ ] 分开跑核心单元、相关非网络集成、静态检查。报告实测平台与未验证范围，再提交独立分支。
