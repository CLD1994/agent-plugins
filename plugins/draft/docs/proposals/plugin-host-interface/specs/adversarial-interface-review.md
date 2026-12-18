# 首版插件接口的对抗评审

[接口清单](stable-interface-review.md) · [安装设计评审](package-sources-review.md) · [目标规格](plugin-host.md)

## 结论

**当前清单不能冻结。** 我按权限变化、入口失效、部分写入、重复请求、格式升级和分发源变动逐项核对了清单与开发分支 `83c7d3a`。下面标明哪些由代码直接支持，哪些还只是契约缺口。这是文档和源码评审，没有运行攻击样本，也不把已有三环境测试当成这些新场景的验收。

已经确定的要求：正式插件只支持已登记的 YAML Wiki；安装来源包括本地、Git 和 npm；安装不等于授权。其余处置是评审建议，未经评审不冻结命令、ABI（Wasm 二进制接口）或过渡方式。

## 阻断冻结的发现

| 优先级与证据 | 场景与不变量 | 修复建议及验收 |
| --- | --- | --- |
| **P1：实例化先于入口校验。** [runner](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/runner.py#L251-L267)先实例化，随后才核对 `run`。WebAssembly 的 [start 节](https://webassembly.github.io/spec/core/syntax/modules.html#start-function)会在实例化时自动执行。 | 一个已授权包的导出签名不对，仍可能在宿主报 ABI 不兼容之前做了工作。不能把「无效模块」当成「无副作用」，也不能仅靠已签名证明 ABI 合规。 | 先在实例化前核对 `run` 签名，并只在调用合法 `run` 时开放宿主接口。只在模块内部初始化内存的代码仍可运行；是否在正式 ABI 一概禁止 start 节另行评审。入口不合法或初始化尝试调用宿主时，均不得产生插件业务效果。用签名的无害样本区分入口校验、纯 Wasm 初始化与宿主调用。 |
| **P1：下载完整不等于发布者可信。** [package](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/package.py#L140-L170)用调用方传入的公钥验签；当前安装只读取本地目录，没有远端获取层。 | npm 的包名、版本或归档校验值，以及 Git 地址和提交，都不能代替维护者对签名公钥的信任。若下载源又自行指定信任根，它就能把“自签成功”冒充可信。 | 三种来源只获取同一类预构建签名包；公钥由维护者独立提供或从已配置的信任记录查得。记录来源解析结果、完整插件身份和签名正文摘要。验证换钥、来源移动、摘要不符、目录或归档结构异常均不会写登记、改变授权或运行插件。 |
| **P1：查询入口的写入目标不绑定。** [read-derived](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/cli.py#L274-L318)在运行前核对目标是否获准，运行后才过滤该目标的发布结果。 | Agent 请求最新汇总 A。一个同时获准写 A、B 的插件可以先写 B；如果 A 没写成，命令报错，但 B 已改变。这里不是越权：它符合通用调用使用全部授权的旧决定，却暴露了这个特定读取入口没有说清楚的副作用。 | 推荐只为 `read-derived` 增加明确的操作约束：命中时只读；刷新时只允许发布请求的目标，不能顺手写插件字段、其他派生页或移交回收项。普通 `invoke` 仍用全部获准能力。验同一签名包在两个入口的差异；若保留通用调用，则必须在命令契约明示额外效果并完整返回回执。 |
| **P1：安装/卸载横跨配置文件和登记数据库。** [registry](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/registry.py#L248-L260)安装先写授权文件再登记；[卸载](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/registry.py#L308-L315)清授权并删登记及待办。 | 磁盘写入失败或进程中断时，不能只看报错猜测它是没装、已撤权但仍有登记、还是已完成。Git/npm 的下载与解析时间越长，越不能把预检时的安装状态视为提交时仍有效。 | 在取包、校验、准备和激活之间明确状态与提交点；提交前复核 Wiki、旧包摘要与当前授权。成功只报已确认状态，未确认可只读查证。对预检后并发升版、权限撤销、清权限后中断做断点对照；旧包不能被半更新替代，也不能被回滚操作重新授予权限。 |
| **P1：实验退出可能截断查证。** 当前 [CLI](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/cli.py#L114-L168)每条插件命令从实验根入口进入；[发布恢复](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/publication_receipts.py#L65-L106)仍核对当前已安装插件和授权。 | 原实验包已写文件或提交系统交接，正式版更换 ABI 或停用实验入口后仍要查历史效果。若读回执必须先重新安装旧包或重授其权限，会把查证和执行混在一起。 | 推荐正式与实验执行身份分开，旧实验保留受限只读证据出口，不因此恢复执行权限；需要动文件的遗留操作另明确维护者权限。验旧包已卸载、签名 ABI 不兼容、权限撤销时仍能读可核验证据，而且没有再次执行。 |
| **P2：结果字段看得见但不够解析。** [CLI](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/cli.py#L128-L189)安装、查询和交接有 `result_type`，有些回执与恢复直接返回结构；[runner](https://github.com/CLD1994/agent-plugins/blob/83c7d3a2d95ad619fc21fa965b8c6113cd19c807/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/runner.py#L57-L77)将缓冲不足作为失败处理。 | 客户端只靠退出码不能区分没受理、插件失败但写入已发生、查询成功但效果仍未确认。插件作者也不能凭参数个数判断返回长度、是否可重试、失败前是否已产生效果。 | 冻结机器可读信封、类型判别、字段缺失规则、退出码与恢复入口；按 Wasm 导入逐个写清参数、编码、缓冲、可重复性和实际提交点。对输出缓冲预检失败、效果完成后输出丢失、同一调用 ID 重放分别核对。不要把当前实现的内部状态或可变默认值直接定为永久协议。 |

## 评审顺序

第一步确认三来源的安装契约和信任根；第二步决定 `read-derived` 的副作用边界，以及旧实验回执的查证路径；第三步冻结机器输出、Wasm 入口和版本。复杂实现须再按[任务 12](../../../../../../.scratch/draft-plugin-host/issues/12-stable-interface-review.md)及[任务 13](../../../../../../.scratch/draft-plugin-host/issues/13-plugin-install-sources.md)写出可执行计划，先建失败对照，再实现。用同一包在 Linux、WSL2 和 Dev Container 验收，不以测试数量代替逐条核对。
