# 普通 Wiki 的入口可达性

## 为什么改

断链检查只能确认已有链接的目标是否存在。两篇笔记可能互相引用，却都无法从 Wiki 首页找到；仅查入链也不能发现这种孤岛。

## 这次改什么

新增只读 `wiki reachability`，从调用者明确指定的一篇或多篇笔记出发验证可达性，分别列出无法到达的笔记和缺失链接。不默认猜测入口或自动补链接。

## 哪些规格需要新增或更新

新增[入口可达性规格](specs/reachability.md)，不改变[链接检查](../plain-wiki-check/specs/wiki-links.md)和[入链查询](../plain-wiki-backlinks/specs/backlinks.md)。

## 这次改动会影响什么

Agent 可找出未纳入导航的笔记，再自行决定如何组织。已有调用者不需改变。
