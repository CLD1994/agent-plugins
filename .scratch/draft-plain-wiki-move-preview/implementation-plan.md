# 普通 Wiki 移页预演实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框（`- [x]`）跟踪各步骤。

**目标：**预演单个 Markdown 文件移动及其链接改写，不触碰文件或索引。

**架构：**沿用现有普通 Wiki 页面扫描与 CommonMark 链接提取。独立规划器以移动前的根内路径标识目标，CLI 只呈现规划结果。

**参考（可选）：**[提案](../../plugins/draft/docs/proposals/plain-wiki-move-preview/proposal.md) · [目标规格](../../plugins/draft/docs/proposals/plain-wiki-move-preview/specs/move-preview.md)

## 全局约束

- 只覆盖普通 Wiki 中可扫描的 Markdown，不触发受管草稿生命周期。
- 改写计划按原 Markdown 目的地文本的位置去重。不应用计划。
- 无法验证会被移动影响的关系时，输出阻碍而不是完整计划。

## 任务 1：生成并显示只读预演

**文件：**新增 `src/draft/wiki_move.py` 和 `tests/integration/test_wiki_move.py`（相对于 Draft runtime），调整 `src/draft/cli.py` 与 `src/draft/cli_results.py`。

**接口：**`preview_move(root: Path, source: str, destination: str) -> WikiMove`；输入根目录与两个根内 Markdown 相对路径。成功返回源文件路径、移动后的文件路径以及按原文本位置定位的改写；遇到阻碍返回非零退出和具体诊断。CLI 为 `draft wiki move-plan ROOT SOURCE DESTINATION [--json]`。

- [x] 先用 CLI 测试复现两个同名依据文件、共享引用定义、入链和锚点；比较预演前后的目录和字节。
- [x] 实现源和目的地检验、移动前目标验证及相对路径重算；接通 CLI。
- [ ] 验证占用、符号链接和无法验证的出链；检查普通 Wiki 链接检查无回归。
- [ ] 检查变更并提交到独立分支。
