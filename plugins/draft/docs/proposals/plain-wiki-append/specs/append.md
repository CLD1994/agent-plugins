# 普通 Wiki 的追加契约

`draft wiki append ROOT NOTE --from-file FILE --expect-sha256 SHA [--json]` 仅追加到已存在的普通 UTF-8 Markdown。原字节和片段字节按顺序拼接，不改编码或换行，不自动补分隔符。成功返回路径与新正文的 SHA-256，JSON 的结果类型是 `wiki.append`。

例如旧正文是 `标题\r\n`，片段是 `\r\n新段落\r\n`，结果保留两个连续的 CRLF。用相同旧摘要重试这次非空追加时，只返回摘要不匹配，不重复追加。

缺页、无效路径、非 UTF-8、旧摘要不匹配或待恢复移页均不修改正文。和更新一样，只保证本地文件系统以及使用同一写锁的写入者，不保证断电持久性或非协作的并发编辑。

[决定来源](../../../discussions/plain-wiki-append.md)
