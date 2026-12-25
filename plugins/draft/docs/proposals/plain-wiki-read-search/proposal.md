# 普通 Wiki 的正文读取和搜索

## 为什么改

当 Agent 沿索引找到一篇笔记，或只记得正文中的一个短语时，不需要把全部 Markdown 读入上下文。

## 这次改什么

提供显式路径读取和字面文本搜索；搜索可以限定单篇或整个 Wiki 的可见 Markdown。

## 哪些规格需要新增或更新

新增[正文读取与搜索规格](specs/note-access.md)，受管 Draft 的[查询规格](../../spec/draft/query-check-and-output.md)不变。

## 这次改动会影响什么

无需登记 Wiki 或生成索引。调用者可以逐篇阅读或按搜索结果选择要读的笔记。
