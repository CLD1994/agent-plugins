# 普通 Wiki 单篇笔记访问实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框跟踪各步骤。

**目标：**在现有普通 Wiki CLI 中按显式路径读取并校验原始字节、跨普通 Wiki 或在指定笔记内搜索正文。

**架构：**同一文件读取边界验证根目录、根相对路径和 UTF-8；CLI 区分正文与按行查询，在既有结果信封内输出。

**参考：**[提案](../../plugins/draft/docs/proposals/plain-wiki-read-search/proposal.md) · [目标规格](../../plugins/draft/docs/proposals/plain-wiki-read-search/specs/note-access.md)

## 全局约束

- 只读，不加载受管 Draft 状态；只用标准库。

### 任务 1：接通单篇笔记访问

**文件：**新增运行时 `src/draft/wiki_notes.py` 和 `tests/integration/test_wiki_notes.py`，修改 `cli.py` 和 `cli_results.py`。

**接口：**`read_note(root: Path, name: str) -> WikiNote` 提供根相对路径、正文与原始字节 SHA-256；`search_notes(root: Path, query: str, *, note: str | None = None) -> WikiNoteSearch` 提供匹配路径及行号。

- [x] 定义结果、路径边界和稳定错误。
- [x] 用临时目录通过 CLI 验收正文、行号、空匹配以及拒绝根外路径和符号链接。
- [x] 验证命令不改变临时目录路径与文件内容；运行相关测试及静态检查。
