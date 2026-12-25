# 普通 Wiki 入口可达性实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框跟踪各步骤。

**目标：**从显式入口辨别可达页面、不可达页面和缺失链接。

**架构：**使用普通 Wiki 的页面发现、CommonMark 链接扫描和路径身份验证。从给定入口遍历文件图，并在无法验证扫描时只返回错误。

**参考：**[提案](../../plugins/draft/docs/proposals/plain-wiki-reachability/proposal.md) · [规格](../../plugins/draft/docs/proposals/plain-wiki-reachability/specs/reachability.md)

## 全局约束

- 只读，不修改既有查链、移页或入链查询的契约；只在 Linux 上验收。

### 任务 1：实现并验收入库入口扫描

**文件：**`wiki_move.py`、`cli.py`、`cli_results.py`、`tests/integration/test_wiki_reachability.py`。

- [x] 实现 `scan_reachability(root: Path, entries: tuple[str, ...]) -> WikiReachability`，用显式路径建立边并去重遍历。
- [x] 通过 CLI 验收同名身份、多入口、循环、孤岛、无入链、缺失、根外、失败与不写入。
- [x] 回归普通 Wiki 集成测试。
