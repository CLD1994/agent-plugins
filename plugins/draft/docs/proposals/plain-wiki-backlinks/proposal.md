# 查找普通 Wiki 笔记的入链

知道一篇笔记的路径后，Agent 可以查看哪些笔记引用它，不必知道链接所用的文字。复用移页预演验证相对链接目标的机制，只查询，不写索引或修改文档。

新增 `draft wiki backlinks`，现有受管 Draft 查询不变。[目标规格](specs/backlinks.md) · [实现计划](implementation-plan.md)
