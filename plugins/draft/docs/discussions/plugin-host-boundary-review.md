# 插件宿主实验中发现的契约问题

[插件事件架构讨论](plugin-event-architecture.md) · [实验 YAML 接口](../proposals/plugin-host-interface/specs/experimental-yaml.md)

本页逐项区分提案应承诺的行为、已实现的实验行为和实施计划中的验收。讨论中的建议不作为实施授权。

## 第一项：实验 YAML 与既有 Wiki 的页头边界

**已确认：** 首版受管理 Wiki 统一使用 YAML 页头。旧 Wiki 由维护者手动迁移：保留原件，在独立副本核对正文、链接、状态及关系，再用已验收的候选版切换。迁移不在尚有写入待恢复时进行。采用统一格式的受管理 Wiki 与普通 Markdown Wiki 分别验收；本次不会在兼容旧页头或专用诊断上增加发布门槛。

### Draft 知道页头的哪些内容

Draft 读取 YAML 页头时检查整段格式。核心字段由 Draft 解释，核心写回可以重新排版这些字段。实验接口把插件数据放在 `plugins` 下，Draft 检查数据形状与归属，核心写回保留这个区块；插件写入接口只替换获准插件自己的区块。移页时，Draft 会更新用 `$page` 明确标记且指向被移动页面的路径，不解释其余插件字段的业务含义。任意未知顶层键不是自由备注。[页头读写源码](https://github.com/CLD1994/agent-plugins/blob/6335baa708f03985b32d098cb0224bec2ac2f95d/plugins/draft/skills/draft/scripts/runtime/src/draft/frontmatter.py#L1828-L1929)

格式不匹配和未知 YAML 字段是两个不同阶段：开发快照的旧格式解析器先找一级标题和紧随其后的引用块，不解析 YAML 页头。将以 `---` 开头的实验页原样放入这个库，按源码会在标题检查处失败。这是旧快照的源码判读，不是首版验收目标。[旧格式读取入口](https://github.com/CLD1994/agent-plugins/blob/6335baa708f03985b32d098cb0224bec2ac2f95d/plugins/draft/skills/draft/scripts/runtime/src/draft/markdown.py#L561-L577)

## 第二项：通知处理器能否写插件自身字段

**现状：** 实验包不能同时声明字段写入和通知处理；一次调用只接收一批，每批最多 16 页。

**已确认：** 通知处理器可按实际授权写自己的字段。Draft 确认写入后，按订阅和权限通知其他插件，不把这笔写入的通知回送给发起插件。其他操作仍可触发它。

**已确认：** 一次插件调用最多提交一批字段写入。批内可以包含多页，只报告一个批量写入结果。

**待讨论：** 单批的容量预算及超限处理。

## 后续议题
- 批量回执的中断状态与查证。
- 本机登记写锁是否影响另一个 Wiki。
