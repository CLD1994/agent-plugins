# 普通 Wiki 的断链检查

## 为什么改

Agent 在无法运行桌面编辑器的环境中仍需要维护已有的 Markdown Wiki。直接运行受管 Draft 的检查需要符合登记及页面结构约定，单纯检查相对链接不需要这些前提。

## 这次改什么

提供 `draft wiki check ROOT`，检查指定目录中的普通 Markdown 链接，不写入文件。

## 哪些规格需要新增或更新

新增[普通 Wiki 链接检查规格](specs/wiki-links.md)。受管根的 [Check 诊断规格](../../spec/draft/query-check-and-output.md#check-诊断合同)不变。

## 这次改动会影响什么

已有 Wiki 不需要转换目录或添加页头即可检查。使用受管 Draft 的调用者不需要改动。
