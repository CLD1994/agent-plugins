# 插件宿主实验中发现的契约问题

[插件事件架构讨论](plugin-event-architecture.md) · [实验 YAML 接口](../proposals/plugin-host-interface/specs/experimental-yaml.md)

本页逐项区分提案应承诺的行为、已实现的实验行为和实施计划中的验收。讨论中的建议不作为实施授权。

## 第一项：实验 YAML 与既有 Wiki 的页头边界

**已经明确：** Draft 根据 Wiki 登记选择页面协议，不按每篇文件的开头猜格式。只有显式新建、已登记的 YAML 隔离库可使用 `plugins` 扩展；已有 Wiki 不自动迁移。恢复前核对登记与未完成操作使用的页面协议；不匹配时停止写入。这些规则已写入设计、核心页头的适用范围和实验接口。

**待讨论：** 当 Agent 把一页带 `plugins` 的实验页面作为受管理页面移入既有 Wiki 时，Draft 怎样说明这不是该库支持的输入。用户在系统文件管理器中直接复制时，Draft 不能拦住复制；讨论的是 Draft 下一次检查、纳管或依赖该页的写入行为。

**建议：** 提案保持不迁移的范围；目标规格明确不把这种页面解释成旧库的有效页面，不自动剥掉字段、不转换库格式。实施计划以同一份页面分别验证隔离库与既有库，再对照写完第一份后更换登记的恢复场景。既有测试证明了部分登记冲突和恢复行为，不把它写成上述跨格式用例已经通过。

### Draft 知道页头的哪些内容

Draft 读取 YAML 页头时检查整段格式。核心字段由 Draft 解释，核心写回可以重新排版这些字段。实验接口把插件数据放在 `plugins` 下，Draft 检查数据形状与归属，核心写回保留这个区块；插件写入接口只替换获准插件自己的区块。移页时，Draft 会更新用 `$page` 明确标记且指向被移动页面的路径，不解释其余插件字段的业务含义。任意未知顶层键不是自由备注。[页头读写源码](https://github.com/CLD1994/agent-plugins/blob/6335baa708f03985b32d098cb0224bec2ac2f95d/plugins/draft/skills/draft/scripts/runtime/src/draft/frontmatter.py#L1828-L1929)

格式不匹配和未知 YAML 字段是两个不同阶段：开发快照的旧格式解析器先找一级标题和紧随其后的引用块，不解析 YAML 页头。将以 `---` 开头的实验页原样放入这个库，按源码会在标题检查处失败。是否要单独指出格式不匹配仍待定；这里只是源码判读，跨格式对照尚未验收。[旧格式读取入口](https://github.com/CLD1994/agent-plugins/blob/6335baa708f03985b32d098cb0224bec2ac2f95d/plugins/draft/skills/draft/scripts/runtime/src/draft/markdown.py#L561-L577)

## 后续议题

- 可写订阅与一批操作的范围。
- 批量回执的中断状态与查证。
- 本机登记写锁是否影响另一个 Wiki。
