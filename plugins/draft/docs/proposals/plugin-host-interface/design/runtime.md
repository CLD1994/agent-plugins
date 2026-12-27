# 运行环境

## Wasm 隔离

Draft 使用 Wasmtime 按需加载 WebAssembly (Wasm) 插件，普通插件在当前 CLI 进程内运行。选择内嵌运行时而非为每次调用启动独立进程，避免非常驻 CLI 每次触发扩展都承担一个新进程的启动成本，同时仍能以 Wasm 的受限导入接口、线性内存及资源上限约束插件。理由与技术对照见[隔离方案](../../../discussions/plugin-architecture/plugin-isolation-options/plugin-isolation-options.md)及[普通插件内嵌、阻塞动作隔离的决定](../../../discussions/plugin-architecture/plugin-architecture.md#2034-决定普通插件内嵌只隔离阻塞动作)。

为落实[运行条件与隔离](../specs/plugins/execution.md#运行条件与隔离)，引擎只链接 Draft 提供的宿主模块，不开放通用 WASI。宿主按[清单的接口主版本](interfaces/manifest.md#接口兼容性)确定导入模块，在实例化前核对实际导入、函数类型和模块入口，在执行合法 `run` 之前拒绝任何业务宿主调用。每一项实际调用通过同一包装层校验运行资格、阶段、Wiki、当次有效操作范围和线性内存；模块初始化或上次调用的内存句柄不能成为绕过检查的入口。指令数、内存和时间分别受约束，调度器传递整条命令剩余预算。具体参数与结果见[Wasm ABI](interfaces/wasm-abi.md#调用约定)。

普通插件与 Draft 同进程运行，Wasmtime 或宿主原生组件崩溃可能使整个 CLI 退出。宿主不以进程退出推断已经开始的写入是否发生，而沿用[操作证据](recovery.md#事实来源)核对核心结果。

## 无法可靠中断的宿主动作

Wasmtime 的时间中断可以约束插件代码，却不能打断已经卡住的系统调用。因此，对于已经获准但无法在当前进程内可靠限时的外部动作，由受控辅助进程执行具体动作，不赋予插件任意起进程的能力。父进程只等当前命令剩余时间，跨等待不持有 Wiki 写锁；不支持单项隔离或如实查证的平台不提供相应能力。参考 [Wasmtime 的 epoch 中断说明](https://docs.wasmtime.dev/api/wasmtime/struct.Config.html#method.epoch_interruption)。

动作可能在等待终止后已经被外部接收，故由[恢复](recovery.md#外部动作的证据)在派发之前建立可查证记录、在响应后保存结果。这落实[回执查证](../specs/plugins/receipts.md#回执查证)对已发生效果的要求。当前设计不引入具体业务插件的系统动作接口。
