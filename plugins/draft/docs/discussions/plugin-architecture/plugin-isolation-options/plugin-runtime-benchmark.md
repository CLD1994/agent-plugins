# Draft 插件运行时首轮实测与候选

[性能验收标准](plugin-cli-performance.md) · 2026-12-17。未改 Draft 产品实现或安装。版本 **Wasmtime 51.0.0** 仅运行我们编写的合成模块，不是上线版本建议。

## 实测结论

未匹配事件的路径不加载 Wasmtime，测不出命令开销增加；真实触发小插件的 Linux 中位数增加 **20–26 ms**，进程峰值 RSS 中位数增加 **11–16 MiB**。主要成本是每进程导入 Python 绑定与加载原生库的阶段（约 14.6–15.7 ms），不是插件运算（约 0.24–0.26 ms）。对这么小的模块，缓存将引擎与编译/加载阶段从约 2.0–2.3 ms 降到约 0.8–0.9 ms，但端到端未稳定变快；不要为缓存投入过多，也不把这个判断推广到大模块。

### Linux x86-64 云环境，端到端毫秒，中位数 / P95

| 条件 | 2 页，第 1 轮 | 2 页，复测 | 120 页 |
| --- | ---: | ---: | ---: |
| 仅真实 Draft 检查 | 134.9 / 183.1 | 139.3 / 164.3 | 168.1 / 211.4 |
| 加路由，未命中 | 130.8 / 159.7 | 135.0 / 163.5 | 163.8 / 214.0 |
| 命中，无编译缓存 | 157.9 / 201.1 | 161.0 / 224.8 | 192.0 / 245.0 |
| 命中，跨进程编译缓存已预热 | 160.6 / 210.1 | 161.5 / 198.9 | 187.6 / 220.6 |

Python 3.12.16，AMD EPYC 云环境，Draft 固定版 `05ffa7f`。测试包装器每次新启 Python 并调用真实入口 `draft wiki check ROOT --json`。其后模拟独立的可触发事件；**不是让真实 Check 触发插件**，也不代表正式回收、汇总工作负载。无插件对照不读路由；其余读取单个固定 JSON 声明。触发组在本进程导入 Wasmtime、创建 Engine/Store、装载一份无 WASI 的核心 Wasm，执行一次返回整数的授权宿主调用。两页各组每轮 50 次，两轮不同固定随机序；120 页各组 25 次；随机交错、先预热每组、每样本新进程。时间从启动到完整退出及收齐输出；“无编译缓存”不等于磁盘/OS 冷启动。RSS 是 Linux 进程峰值，不是所有进程树或 GPU 显存。P95 仅描述这批观测，版本和主机变化要复测。

另外验证了四个合成断言：授权调用可运行、没有链接的 WASI 导入不可用、没有授权的 Draft 宿主函数不可用、燃料上限中断无限循环。这不替代发布签名/更新、宿主超时或沙箱安全评审。官方 wheel 压缩约 9.5 MB，Linux 原生动态库展开约 29 MiB，不与内存峰值混算。

### Windows ARM64 Spark

原生 Python 3.12.10，各 40 次随机交错。最小 Python 进程 **99.51 / 114.94 ms**，懒加载判断但未触发 **97.47 / 112.89 ms**。这是 Python 合成测量，**不是**上方 Linux 的 Draft 检查，也不能从中减出 Windows 的 Wasmtime 运行成本。已在云端下载并校验官方 ARM64 wheel，但 Spark 直接下载官方 wheel 和便携版超时，获准的文件传输也因 TLS 失败。**Windows 实际触发成本尚未知**，未安装运行时。原生 ARM64 wheel 存在与 [Wasmtime 平台支持分级](https://docs.wasmtime.dev/stability-tiers.html)不是一回事。

## 扩大候选：改变运行时不应迫使插件重写

| 候选 | 适合之处 | 本轮结论 |
| --- | --- | --- |
| Wasmtime / Python | 原生 ARM64 wheel、已测 Linux；现有 Python 外壳改动最少 | 保留首选，不定案。不在 stock Python SDK 假定能切 Winch；公开 `Config.strategy` 仅接受 auto/cranelift。 |
| [Wasmi](https://github.com/wasmi-labs/wasmi/releases/tag/v2.0.6) | 解释执行、同一个 Core Wasm、原生 Windows ARM64 发布包，支持指令预算 | **第一对照**。没有同等易用的已验证 Python wheel；对比需把原生适配层或 worker 启动也算进去。 |
| [WAMR](https://github.com/wasm-micro-runtime/wasm-micro-runtime/blob/main/doc/build_wamr.md) / [wazero](https://github.com/wazero/wazero) | WAMR 可做小构建，wazero 可做无 CGO 的 Go worker | Windows ARM64 未核到可直接复用的同类发布包；构建与集成成本高于 Wasmi，后备而非下一轮必做。 |
| [Luau](https://luau.org/sandbox/) / [QuickJS-NG](https://github.com/quickjs-ng/quickjs/releases/tag/v0.18.0) | 受限宿主可为 Lua/JS 作者提供轻量脚本体验 | 改变插件输入和 SDK；需定制宿主与 ARM64 验收，不拿通用脚本解释器当沙箱，本页下方已补 Linux 同任务对照，Windows ARM64 仍未测。 |
| OS 原生沙箱 | [Windows AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation) / [Linux Bubblewrap](https://github.com/containers/bubblewrap) | 更适合额外的进程隔离或确需原生程序时评估，非统一 ABI，不把普通子进程当降级。 |

**首轮的历史建议（已被下方补测和选型决定取代）**：继续做 Wasmtime 与 Wasmi 的同任务对照。Windows ARM64 先补原生触发组，Linux 保留相同无触发基线。用同一份无 WASI、无安装钩子的 Wasm，以相同宿主能力和资源上限跑真实受限维护；再判断是否值得维护第二运行时。此轮不选定生产运行时，也没有开工。

## 同任务补测：Luau 与 Wasmtime

同一台 Linux x86-64 云机（AMD EPYC 9V74），Python 3.12.16、Draft `05ffa7f`。Luau [0.750](https://github.com/luau-lang/luau/releases/tag/0.750) 用 GCC 14.2、`-O2` 构建为仅按需加载的 C++/ctypes 小适配器，不带 JIT；Wasmtime 51.0.0 使用官方 Python wheel 和默认编译器。Luau 与 Wasm 模块各调用一次同一个 Python 宿主函数 `count_due()` 返回 1，再返回 42；检验返回值及调用次数。没有开放通用文件、网络或进程 API，也没有用该微基准验证资源隔离。在 Luau 组每次从源码编译；Wasmtime 从普通 Wasm 加载，分别使用无缓存和已预热的编译缓存。

固定 wrapper 先跑真正的 `draft wiki check --json`，再模拟挂钩；两个未触发组均不载入引擎，未命中组只有合成布尔判断，未做生产级发现、清单读取或匹配。计时包含新 Python 进程启动、完整退出及收集输出。各组先热身三次；用固定随机序交错，一次一个新进程，2 页每组 60 次、120 页每组 40 次，合计 500 个计时样本。操作系统页缓存已预热；不是机器冷启动，也没有并发压测。

| 组 | 2 页端到端 中位 / P95 (ms) | 120 页端到端 中位 / P95 (ms) | 挂钩中位，2 / 120 页 (ms) | 峰值 RSS 中位，2 / 120 页 (MiB) |
| --- | ---: | ---: | ---: | ---: |
| 不运行插件 | 129.71 / 160.77 | 156.42 / 181.48 | — | 20.56 / 21.06 |
| 有订阅但未命中 | 132.22 / 155.31 | 153.57 / 186.65 | — | 20.56 / 21.06 |
| Luau | 133.88 / 184.79 | 159.91 / 195.29 | 3.05 / 3.09 | 22.87 / 23.24 |
| Wasmtime，无编译缓存 | 154.38 / 178.24 | 175.75 / 223.29 | 16.85 / 18.11 | 34.90 / 34.94 |
| Wasmtime，热编译缓存 | 154.41 / 196.60 | 181.33 / 201.93 | 15.72 / 16.30 | 30.79 / 30.82 |

Luau 比无缓存 Wasmtime 的端到端中位快约 16–21 ms；2 页 P95 并未随之降低。挂钩段约快 5–6 倍，差距主要在绑定和动态库加载（2.9 vs 14.9–15.3 ms），不是语言运算。Luau 挂钩包括 VM 销毁，Wasmtime 的同段不含显式销毁，两者完整进程退出均被计入端到端。小模块缓存节省编译/装载时间，没有稳定降低整条命令耗时。Luau 裁剪构建动态库为 1,230,448 字节，Wasmtime 通用随包动态库为 29,652,264 字节；不是同功能构建或完整产品安装体积。此结果不能推出 Luau 在复杂业务里更快、在 Windows ARM64 更快，或已经适合执行第三方代码。支持生产前先补 ARM64 工件与同任务验证，并将宿主调用、超时和授权路径纳入试验。

[实验来源（固定 Git 版本）](https://github.com/CLD1994/agent-plugins/tree/23dc058911c46862d50e3307e7b1b68ae2012044/plugins/draft/docs/discussions/fixtures/plugin-runtime-luau)

## 选型结果

蓝度在 2026-12-17 确认首版采用 Wasmtime；速度不再是区分 Wasmtime 与 Luau 的门槛。原生 Windows ARM64 暂不影响本轮选型。详情见[选型与后续验收](plugin-isolation-options.md)。本页的测试版本只提供性能证据，不是产品依赖锁定。
