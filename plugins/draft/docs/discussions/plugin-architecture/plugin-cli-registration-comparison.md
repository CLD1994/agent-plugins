# CLI 插件命令注册对照

2026-12-17 · [Draft 公共接口草案](https://github.com/CLD1994/agent-plugins/blob/891cd22c78a83b66fd22e47d0fd26fe8854e4d5a/plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [命令设计](https://github.com/CLD1994/agent-plugins/blob/891cd22c78a83b66fd22e47d0fd26fe8854e4d5a/plugins/draft/docs/proposals/plugin-host-interface/design.md)

| 对照项目 | 如何注册、发现和调用 | Draft 借什么 |
| --- | --- | --- |
| [kubectl](https://kubernetes.io/docs/tasks/extend-kubectl/kubectl-plugins/) / [Cargo](https://doc.rust-lang.org/book/ch14-05-extending-cargo.html) | 在 PATH 放 `kubectl-foo` / `cargo-foo` 命令，通过宿主像内置子命令一样调用。kubectl 能列出发现的可执行文件，报告名称冲突或遮蔽；限制覆盖现有核心命令。靠文件名发现不需要运行插件，但不提供插件完整参数和权限描述。 | 借明确冲突诊断，不照搬 PATH 自动发现后执行原生程序。命令短是体验取舍，不决定执行隔离。 |
| [GitHub CLI](https://cli.github.com/manual/gh_extension) | 既可 `gh foo`，也有 [`gh extension exec foo`](https://cli.github.com/manual/gh_extension_exec)。扩展不覆盖核心；遇同名时显式入口仍能调用扩展。扩展由脚本或可执行包实现。 | 固定、无歧义的限定名称最适合 Agent；别名可以是后续便利层，不应成为第三方默认权利或授权来源。 |
| [Nushell](https://www.nushell.sh/book/plugins.html) | 有注册表，记录插件命令签名、参数、输入输出类型及帮助；[`plugin add`](https://www.nushell.sh/commands/docs/plugin_add.html) 会启动插件来取得签名，与在会话启用命令分开。 | 借结构化签名与登记、启用和调用分开；Draft 选择静态清单，不能为了登记或查询帮助先跑插件。 |
| [PowerShell 命令冲突](https://learn.microsoft.com/en-us/powershell/scripting/developer/module/installing-a-powershell-module?view=powershell-7) | 能用模块名限定命令以避开同名定义；[精确名称 Get-Command](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/get-command?view=powershell-7.6) 默认可能自动导入模块。 | 借限定名称，不借命令查找即导入。 |
| [MCP 工具规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)（接口类比，不是 CLI） | `tools/list` 提供工具名与结构化输入，`tools/call` 独立调用；[只读等注解不是权限保障](https://blog.modelcontextprotocol.io/posts/2026-03-16-tool-annotations/)。 | 借机器可读的发现和调用分离，不要求实现 MCP。清单声明的副作用用于提示，实际由宿主能力限制强制。 |

推荐组合：命令标识固定由插件 ID 和动词组成、机器可读清单列出输入和可能效果、只有显式执行才按需装载 Wasmtime。若以后需要短命令，可由 Draft 管理经过显式配置的别名，且不遮蔽核心。上面的不同项目都是可借鉴的接口设计，并不证明其中的宿主机制能直接作为 Draft 的隔离方案。

边界样本：第三方命名与核心已有命令冲突；两个插件各自注册 `latest`；列举命令时 Wasmtime 不加载；描述标“只读”而插件试图写；升级时展示签名改变但未授权能力扩大。这里只记录选型讨论，没有实测、改代码或决定 CLI 语法。
