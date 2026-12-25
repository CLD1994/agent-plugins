# 普通 Wiki 入链实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框跟踪各步骤。

**目标：**按显式路径查找其他普通 Markdown 笔记的可验证入链。

**架构：**沿用普通 Wiki 的可见文件范围及移页扫描器。移页按改写位置去重，查询则保留正文的每处引用。CLI 通过既有信封提供可见结果与错误。

**参考：**[提案](../../plugins/draft/docs/proposals/plain-wiki-backlinks/proposal.md) · [目标规格](../../plugins/draft/docs/proposals/plain-wiki-backlinks/specs/backlinks.md)

## 全局约束

- 只读，保留现有移页和入链核验语义，不进入受管 Draft。

### 任务 1：接通入链查询

**文件：**修改运行时 `wiki_move.py`、`cli.py`、`cli_results.py`；新增 `tests/integration/test_wiki_backlinks.py`。

**接口：**`read_backlinks(root: Path, note: str) -> WikiBacklinks` 返回笔记路径及逐处入链。

- [x] 复用相对目标验证，区分引用次数与移动改写次数。
- [x] 验收同名笔记、共享引用定义、编码后的相对路径，以及无法证明完整时的阻碍。
- [x] 在临时 Wiki 通过 CLI 验证无写入，回归普通 Wiki 的预演和恢复。
