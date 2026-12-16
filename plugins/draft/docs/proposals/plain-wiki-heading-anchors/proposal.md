# 给普通 Wiki 增加标题链接检查

在 `draft wiki check ROOT` 增加可选的 `--anchors`。将目标文件缺失、精确标题缺失与无法确定分开。默认扫描和输出不变。检查不修改标题、链接或索引，不尝试还原 GitHub、Obsidian 或其他渲染器的完整规则。

[目标规格](specs/heading-anchors.md) · [实现计划](implementation-plan.md)
