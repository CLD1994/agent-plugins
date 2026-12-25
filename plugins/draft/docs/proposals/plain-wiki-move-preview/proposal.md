# 普通 Wiki 的移页预演

## 为什么改

移动 Markdown 页面后，原链接可能指向另一篇同名笔记，即使扫描结果没有断链。Agent 需要在移动前知道哪些链接会改以及它们应继续指向什么。

## 这次改什么

在明确 Wiki 根内预演单篇 Markdown 移动，列出入链和出链的改写，不写正文或索引。

## 哪些规格需要新增或更新

新增[移页预演规格](specs/move-preview.md)，不改变受管 Draft 的[结构操作规格](../../spec/draft/structure.md)。

## 这次改动会影响什么

Agent 可先检查移动的全部链接影响；真正写回由独立的[移页写回提案](../plain-wiki-move-apply/proposal.md)负责。

[同名来源反例](../../discussions/plain-wiki-move-preview.md)
