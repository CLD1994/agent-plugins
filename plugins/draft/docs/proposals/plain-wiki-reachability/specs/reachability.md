# 普通 Wiki 的入口可达性

`draft wiki reachability ROOT ENTRY [ENTRY ...] [--json]` 从一个或多个显式指定的可见 Markdown 路径出发，沿能验证目标身份的正文相对链接和嵌入前进。结果按路径列出 `entries`、`reachable`、`unreachable`，另外列出可确认的 `missing_links`（来源、行号和原链接）。重复入口去重，循环不会重复遍历。检查成功退出 0，即使存在缺失链接或不可达笔记。

例如 `README.md` 指向 `guide.md`，`a.md` 与 `b.md` 互相引用，但没有从 README 到二者的路径。仅指定 README 时，a 与 b 都不可达；再指定 a 时，二者都可达。路径同名不会合并；文件锚点不影响目标文件身份。

不可读取或解析的可见来源、错误入口、遇到无法验证的别名或转义都返回非零错误，不报告不可达列表。外部 URI、根外链接、隐藏笔记及非 Markdown 文件不作为遍历目标。不保证并发修改下的快照，不写正文、配置或缓存，不自动补链接。首轮实际验收在 Linux。

[决定来源](../../../discussions/plain-wiki-reachability.md)
