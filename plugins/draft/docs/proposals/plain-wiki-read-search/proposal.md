# 按路径读取和搜索普通 Wiki 正文

沿索引里的相对 Markdown 链接找到下一篇笔记后，Agent 可以只读取这篇笔记，或先用短语搜索可见笔记、再按结果路径读取正文，而不必加载整座 Wiki。实现不需要登记 Wiki 根，也不会生成索引。

新增普通 Wiki 的 `read` 和 `search`，现有受管理项目的查询保持不变。[目标规格](specs/note-access.md) · [实现计划](implementation-plan.md)
