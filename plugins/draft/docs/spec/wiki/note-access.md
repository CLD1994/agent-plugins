# 普通 Wiki 的读取与搜索

普通 Wiki 是由 Markdown 文件及其相对链接组成的目录，不要求 Draft 登记，也不要求页面采用受管 Wiki 的页头或目录结构。所有 `draft wiki` 命令均显式指定 Wiki 根目录 ROOT。

`draft wiki read ROOT NOTE [--json]` 读取单篇 UTF-8 Markdown。`draft wiki search ROOT TEXT [--note NOTE] [--json]` 在 Wiki 中搜索可见的 Markdown 文件；指定 `--note` 时，只搜索该笔记。搜索沿用普通 Wiki 链接检查的文件范围，忽略隐藏目录、符号链接和目录联接。不登记 Wiki，也不跟随正文里的链接。

| 条件 | 结果 |
| --- | --- |
| 根目录有效，NOTE 指向可读的普通 Markdown 文件 | 读取输出原正文。JSON 中以 `path` 返回根相对路径，以 `content` 返回正文，以 `sha256` 返回原始文件字节的 SHA-256。 |
| 搜索词是非空的单行文本，且范围内文件均可读 | 区分大小写，按根相对路径排序，同一文件按正文顺序返回包含原文字面量的行。每行只返回一次，`path` 是根相对路径，`line` 从 1 开始，`text` 不包含换行符。无匹配是成功，`matches` 为空。 |
| NOTE 不是用斜杠分隔的可移植根相对路径，或者含隐藏组件 | 报告无效路径，不尝试按 URL 解码或按标题查找。 |
| 根不是普通目录，或 NOTE 路径不存在、含符号链接或目录联接、末端不是普通文件，或正文不是有效 UTF-8 | 不返回内容或部分匹配；报告无法读取的位置或原因。 |
| 搜索词为空或含换行 | 报告无效搜索词。 |

NOTE 采用实际文件名，包括其 `.md` 后缀。索引里的 `[开始](topics/Start%20Here.md)` 指向 `topics/Start Here.md`；CLI 参数使用后一种写法。命令不创建或修改文件。此接口面向没有并行改动目录结构的本地 Wiki，不是并发文件系统隔离边界。
