# 普通 Wiki 安全追加实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框跟踪各步骤。

**目标：**只提供新增片段和旧摘要，就能安全追加原始 UTF-8 字节。

**架构：**在既有写锁内读取旧正文并验摘要，拼接后走现有的同目录暂存发布。CLI 返回追加后的摘要。

**参考：**[提案](../../plugins/draft/docs/proposals/plain-wiki-append/proposal.md) · [规格](../../plugins/draft/docs/proposals/plain-wiki-append/specs/append.md)

## 全局约束

- 不改变受管 Draft、现有更新、恢复流程和路径校验。

### 任务 1：接通追加

**文件：**运行时 `wiki_write.py`、`cli.py`、`cli_results.py` 和 `tests/integration/test_wiki_write.py`。

- [x] 增加 `append_wiki_page(root, path, suffix, *, expected_sha256)` 并接入 CLI。
- [x] 通过入口验收 CRLF、UTF-8、权限位和旧摘要重放保护。
- [x] 回归普通 Wiki 集成测试。
