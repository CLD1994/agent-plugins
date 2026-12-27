# 插件清单结构与入口声明

2026 年 12 月 28 日

## 为什么讨论

蓝度评审设计时提出，清单应说明所有字段的结构、含义和限制，辅以能够与定义对应的例子。旧计数插件清单将接口版本与 `runtime.abi` 重复声明；`runtime.notification.command` 还必须指向公开命令，使只需要响应事件的插件也必须为 Agent 暴露命令。前者可能表达相互矛盾的信息，后者将内部处理入口和公开命令的职责耦合。

## 已确认的决定

- 宿主接口版本由 `interface` 唯一声明，宿主根据主版本确定 Wasm 导入模块名。具体规则已在[插件清单](../../proposals/plugin-host-interface/design/interfaces/manifest.md#接口兼容性)中体现；旧实验入口按原格式识别，不改变历史回执查证。
- 事件处理器独立于 Agent 公开命令，不要求注册额外命令。仍按同一次核心操作合并获准通知；插件的内部入口不出现在命令发现中。蓝度明确认可该分工，[插件事件规格](../../proposals/plugin-host-interface/specs/plugins/events.md#核心变更通知)记录行为。

## 清单结构的设计取舍

常清提出去除没有独立职责的 `runtime` 包装对象，将安装身份、命令、宿主能力需求、事件、Hook、自动维护、设置、依赖和提供的能力直接按职责声明。内部 `handler` 只用于插件的分发，不额外引入多个 Wasm 导出；公开命令由 `name` 标识，事件、维护和公开能力入口不因共用内部处理逻辑而变成 Agent 命令。这避免将事件或能力转交与 CLI 参数格式强行耦合。

发行版本建议采用 SemVer；具体插件依赖使用明确的版本范围，能力的输入与结果使用 JSON Schema 表达，以免再发明一种通用数据描述语言。以上具体字段编码及验证范围由常清提出，随完整清单设计交蓝度评审，不当作此前逐条确认的选择。

仍需确定全部 Hook 点位、拒绝/修改结果、顺序及失败策略，以及能力调用的精确寻址、错误与查证接口。这些属于相应技术契约的后续评审，不以清单示例代替。

[插件清单设计](../../proposals/plugin-host-interface/design/interfaces/manifest.md) · [插件宿主提案](../../proposals/plugin-host-interface/proposal.md) · [返回架构讨论](plugin-architecture.md)
