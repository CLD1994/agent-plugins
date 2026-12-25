# 普通 Wiki 断链检查实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框跟踪。

**目标：**让未登记的目录能通过 Draft CLI 检查相对链接。
**架构：**在进入受管根发现之前分流普通 Wiki 命令；复用现有 CommonMark 链接提取，独立处理文件枚举和目标检查。
**参考：**[提案](../../plugins/draft/docs/proposals/plain-wiki-check/proposal.md)。

## 全局约束

不写 Wiki、不处理远端请求、不改变受管根检查。

### 任务 1：从 CLI 验证普通目录

- 修改：运行时的 `draft/cli.py` 和 `draft/cli_results.py`。
- 新建：运行时的 `draft/wiki.py`。
- 测试：`tests/integration/test_wiki_check.py`。

- [x] 从实际 CLI 入口验证未知命令的失败，再加入只读检查入口。
- [x] 覆盖有效相对链接、缺失目标、根外链接、代码块、符号链接和不可读文件。
- [x] 运行新增用例、相关回归和 Markdown 链接检查，再提交。
