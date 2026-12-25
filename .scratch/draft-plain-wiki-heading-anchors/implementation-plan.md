# 普通 Wiki 标题片段检查实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框跟踪各步骤。

**目标：**在不改变默认检查的情况下，按明确的标题文本约定报告缺失和不确定。

**架构：**只在启用时，从原扫描已读的页面建立标题表；文件诊断优先，其余按路径与片段解析结果定位。结果复用已有 Wiki 诊断输出。

**参考：**[提案](../../plugins/draft/docs/proposals/plain-wiki-heading-anchors/proposal.md) · [目标规格](../../plugins/draft/docs/proposals/plain-wiki-heading-anchors/specs/heading-anchors.md)

## 全局约束

- 只读；不进入受管 Check，不实现特定渲染器完整规则。

### 任务 1：启用精确标题检查

**文件：**`wiki.py`、`wiki_anchors.py`、`cli.py`、`tests/integration/test_wiki_anchors.py`。

- [x] 加开关和分类诊断，复用现有可见扫描。
- [x] 验收编码、匹配、未验证、链接行号、默认行为和字节不变。
- [x] 回归普通 Wiki 及单元测试，并对照现有检查输出。
