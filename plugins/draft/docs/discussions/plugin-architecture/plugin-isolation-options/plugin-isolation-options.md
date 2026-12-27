# 第三方插件的默认权限隔离：候选对照

[架构主讨论](../plugin-architecture.md) · 2026-12-17：基于公开证据的方案，未在 Draft 或目标电脑实装。

这是当时的候选对照。2026 年 12 月 28 日确认的前置 Hook 预演边界见[操作生命周期讨论](../plugin-hook-lifecycle.md#已确认的行为边界)。

## 已选定：按需 Wasmtime，不链接通用 WASI

蓝度认同[声明式优先与版本级治理](steam-workshop-mod-security.md)的方向。先按两条路径验证：数据包由核心解释，未运行 Wasm 插件的命令不加载运行时；真正有编程需求的插件才使用 Wasmtime。先使用小型 Wasm 核心模块与少量明确的宿主接口，不把 WASI 或组件层 SDK 作为第一阶段前提。蓝度于 2026-12-17 确认采用 Wasmtime 作为首版可执行插件运行时。依据是 [Linux 同任务速度对照](plugin-runtime-benchmark.md)、现有 Python 接入路径、独立的 Core Wasm 插件格式和上游维护路径。此决定不锁定具体版本，也不把原型结果视为正式插件安全或发布验收。

Draft 仍是 Python CLI。插件编译成 Wasm 文件；Draft 创建受限实例并只连接明确列出的宿主函数，不提供通用 WASI 文件系统、环境变量、网络、进程接口，也不把 Wiki 目录映射进去。声明的能力与维护者按库授予的能力取交集，升级增加能力需要新授权；不把库里的插件声明当作执行授权。宿主从本次调用的授权上下文判断插件及库，不相信插件自报的库、路径或身份。

回收插件接到维护事件后负责从 Draft 自管回收站推进到系统回收站；核心保留自管状态、锁、恢复和交接凭据的校验，不承担是否与何时交接的插件逻辑。操作系统侧能力的具体实现归属见[公共接口讨论](../plugin-architecture.md#先分清删除与系统回收站交接)。汇总插件读取选定的来源快照，只提交自己获准的汇总产物；Draft 校验来源修订与写回目标。普通插件没有任意文件写入、通用命令执行或原始回收日志接口。首版可先实验小的输入/结果协议，不因为 Rust 示例使用 WIT 就默认 Python host 已验证同样接口。

## 现成参考与取舍

| 候选 | 可复用的部分 | 对 Draft 的主要代价 |
| --- | --- | --- |
| Wasmtime / wasmtime-py | 执行隔离与宿主函数；[官方插件示例](https://docs.wasmtime.dev/wasip2-plugins.html)可借鉴组件接口；[PyPI 51.0.0](https://pypi.org/project/wasmtime/51.0.0/#files)有 Windows ARM64 wheel，[SDK](https://github.com/bytecodealliance/wasmtime-py)声明支持 64 位 Python 3.9+ | 权限授予、生命周期、事件、超时与兼容 ABI 由 Draft 负责，有原生运行时依赖；发布 wheel 不等于真机通过。 |
| Extism | [已有插件封装、manifest 与 Host SDK](https://extism.org/docs/concepts/manifest/)，可借鉴路径、联网配置和宿主调用模型 | [Python SDK](https://github.com/extism/python-sdk)公开平台表只列 Windows x86_64，不把通用 Python wheel 误认成原生 ARM64 运行时。 |
| Deno | [已有默认权限限制](https://docs.deno.com/runtime/reference/permissions/)，适合希望以 JS/TS 为主的生态 | 增加另一套运行时；禁止未经审核的子进程、FFI 和权限提示，不把宽授权下的子进程当沙箱。 |
| 原生可执行文件 + OS 沙箱 | [Windows AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation)提供本机隔离原语，可以支持既有二进制 | Linux 和 Windows 的安装、权限模型与测试分别负责；普通子进程和 JSON 消息不等于实际隔离，留作有原生扩展需求时评估。 |

Wasm 指令/内存/运行时间须设上限。宿主函数也需要自己的超时、输入大小与调用次数预算：Wasmtime 官方说明 [fuel 与 epoch 不会中断卡在宿主函数里的执行](https://docs.wasmtime.dev/api/wasmtime/struct.Config.html)。同进程嵌入也不是操作系统层面的故障隔离；若需要硬停止或更强故障隔离，可将 Wasm host 放进受控 worker，不让第三方任意本机程序冒充受限插件。不能建立承诺的限制时关闭该插件能力，核心流程继续按既有规则处理。

## 为什么不是现在就做原生沙箱

先面向 Linux，Windows 上通过 WSL2 / Dev Container 开发。原生 Windows ARM64 不作为本轮选型门槛，并非取消既有 Windows 支持任务。首版不同时维护 Wasmi、WAMR 或 Luau 后端；保持宿主能力与插件约定独立，未来有新需求再评估其他后端。普通裸进程不作为降级方案。

## 最小验证，不先迁移现有功能

先用 Linux / WSL2 / Dev Container 的隔离环境，以结论汇总为第一条有业务意义的工作流，并用仓库外示例检验公共接口。通过版本握手与真实 CLI/宿主入口断言：

1. 授权读取指定 Wiki 一篇测试页，并只将一个结果写到获准目标；未授权读其他根、读凭据、写其他文件、联网与起进程全部不能完成。
2. 未启用及权限升级未授权的同一插件不会运行；笔记正文、被克隆仓库声明、插件自报身份均不改变授权。
3. 插件卡住、返回无效响应或宿主调用超时时，核心已完成的写入仍成功，有可辨认的插件错误；未确认交接不被重试成重复交付。
4. 预演不运行插件；平台 / 运行时不可用不退回裸子进程。记录触发和非触发路径、打包证据以及失败补办。手动显式读取最新汇总时，写回失败直接报错，不交付旧结果。

不先安装到用户现用环境，不在真实 Wiki 验证，不把模拟文件权限当操作系统级证明。

## CLI 轻量约束

运行时选型还须通过[命令启动与插件快路径验收](plugin-cli-performance.md)。核心不应为不运行的插件支付启动成本，也不通过降低隔离来换启动速度。

## 运行时替换究竟改哪一层

不要把 Draft 领域能力、插件二进制约定与宿主使用引擎的方式混叫“接口”。例如「插件可读获准页面、提交自己有权写的汇总」是 Draft 的能力，与引擎无关；模块导出 `on_event`、导入获准的 Draft 宿主函数及输入输出编码，是 Core Wasm 包的约定；Python 如何配置 Store、挂接宿主函数、设置预算、捕获异常，是运行时适配层。

Wasmtime、Wasmi 和 WAMR 是 WebAssembly 的独立实现，不是版本序列。Wasmtime 与 WAMR 都曾列在 [Bytecode Alliance 创立贡献](https://bytecodealliance.org/press/formation)中，WAMR [后来独立发展](https://bytecodealliance.org/articles/wamr-announcement)；[Wasmi 早期由 Parity 维护](https://github.com/wasmi-labs/wasmi/blob/main/NEWS.md)，虽参考 [Wasmtime 的 API 形状](https://github.com/wasmi-labs/wasmi)，并非同一引擎。用同一份共同支持的 Core Wasm 与同一宿主约定，可以保持插件包和业务能力，分别更换宿主适配。各引擎的原生预编译缓存、SDK、资源和故障语义不可假定可互换。

Lua 衍生的 [Luau](https://luau.org/compatibility/) 或 JavaScript 引擎 [QuickJS-NG](https://quickjs-ng.github.io/quickjs/) 如果接为原生脚本宿主，仍可复用相同业务协议和授权判断，但需要新的脚本入口/注册和数据绑定，现成 `.wasm` 插件不能直接装进它们。反过来，若某种语言使用工具链产出符合约定的 `.wasm`，在该用法中仍是 Wasm 插件，不需新增对应语言 VM。

[Obsidian 插件架构对照](../obsidian-plugin-architecture-comparison.md)：借生命周期、兼容清单和发布治理，不借插件继承应用权限。
