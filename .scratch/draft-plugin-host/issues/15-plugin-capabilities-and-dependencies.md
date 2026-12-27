# 通用插件能力与依赖

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪验收。

Status: needs-info
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/dependencies.md
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/capabilities.md
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/execution.md
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/receipts.md
Parent: .scratch/draft-plugin-host/map.md

## 目标与范围

交付通用能力公开、依赖声明、寻找提供方、受控调用和请求查证。调用方可以依赖具体插件身份或可替换接口，调用链可以跨多个插件，但不得循环运行或扩大授权。以独立签名的参考插件验证公开契约，不将具体业务插件的实现纳入宿主。

[依赖规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/dependencies.md) · [能力规格](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/capabilities.md) · [能力分发](../../../plugins/draft/docs/proposals/plugin-host-interface/design/dispatch.md#插件依赖与能力的分发) · [清单](../../../plugins/draft/docs/proposals/plugin-host-interface/design/interfaces/manifest.md) · [Wasm ABI](../../../plugins/draft/docs/proposals/plugin-host-interface/design/interfaces/wasm-abi.md)

## 依赖与待决问题

Blocked by:
- [从安装包运行首个第三方计数器](01-installed-counter.md)：具备独立的签名、安装及调用样本。
- [验证六类变更通知与插件启停](02-lifecycle-notices.md)：具备生命周期与授权验证。
- [一次写入两页插件字段](03-metadata-batch.md)：具备公用写入及回执验证。
- [整条命令的授权与时间边界](07-command-boundary.md)：具备共同授权快照和预算。

进入接口实现前确认[清单的依赖与公开能力结构](../../../plugins/draft/docs/proposals/plugin-host-interface/design/interfaces/manifest.md#插件依赖)、版本范围编码、请求标识及回执查证入口、调用上下文与返回格式、资源预算及各运行阶段可以产生的效果。先收口[扩展点](../../../plugins/draft/docs/discussions/plugin-architecture/plugin-hook-lifecycle.md)的执行限制；不把前置 Hook 内的嵌套调用作为绕过写入限制的入口。旧候选仅作兼容与回归对照，不冻结其查询 ABI。

接口评审须明确可选提供方身份参数是否需要保留及其含义，不能覆盖维护者已确认的选择；补齐调用方发起前已知编号的独立查证入口与结果、错误格式，使原提供方效果仍可定位。

## 实施步骤与验收

### 静态声明、安装与依赖

- [ ] 用独立签名样本先写声明解析测试，覆盖具体身份及版本限制、可替换接口名称和版本、必需/可选、重复声明、非法身份、缺失入口、未知版本。
- [ ] 复用 `plugin_host/contracts.py`、`capability_declarations.py`、`registry.py` 及静态 CLI 发现，而非新增一套平行的登记权威。安装 A 时验证缺失 B 的情况：仅 A 安装，不下载或启动 B、不授予任何权限；检查依赖不运行 Wasm。依赖补齐后启用；选错版本、停用/卸载/撤权、原接口选择失效时，必需依赖的调用方不运行。可选依赖缺失时仍能执行独立功能。
- [ ] 在两个兼容接口提供方、一项具体身份依赖及不同 Wiki 的夹具上验证发现、明确选择、清除选择、原选择失效、不自动替换指定依赖、权限隔离。对必需依赖循环验证启用拒绝。

### 能力调用与授权

- [ ] 使用三个参考插件分别提供纯计算、查询和自有字段更新能力。构造 A→B→C 的成功调用，再构造 A→B→A 的运行时循环、提供方忙碌、预算耗尽以及不同 Wiki 的独立调用；循环在下一插件启动前拒绝，忙碌不无限等待。
- [ ] 实施宿主分发和 Wasm 调用接口，复用现有受限运行入口与共享预算，传递同一次命令下的各级调用身份、包版本、操作标识和授权范围。不能重新为每一级调用授予完整预算，不跨插件执行持有核心写锁。
- [ ] 对照调用授权与底层直接写权限：A 获准调用 B 的添加字段能力、B 有自有字段写权限但 A 无权直接写 B 字段时，调用成功且只有 B 的已授权目标改变；分别撤去 A 的使用授权、B 的提供授权和 B 的写权限，验证均拒绝相应操作。A/B 对公共与私有目录读取范围不同、B→C 尝试扩大范围时，结果不越权。未授权外部操作、非本阶段允许的操作均不执行。另以核心预演前置处理器调用 B、B 调用 C 的路径验证阶段沿链传播：纯计算和获准读取仍可完成，任何实际持久写入、通知发布或外部动作均不得产生；无法安全完成时不报告预演通过。
- [ ] 校验实际结果类型、参数、缺失、歧义、不可用、未授权、循环、超时和失败；纯计算不强制造读取证据，依赖数据的返回保留实际来源。验证已知不合法的输出区间和零容量在调用前拒绝。

### 真实效果与独立回执

- [ ] 在 B 获准写入后令 A 失败、提供方回复丢失、返回缓冲区不足、原操作记录不足或恢复未完成；按调用前已知的请求标识查证，不因外层调用失败报告已确认写入未执行；同一原编号不重复产生写入。
- [ ] 同时安装 B、C 两个兼容提供方，维护者选择 B 时，即使调用参数指 C 也不能改写 C；B 停用不自动替换，清除选择且两家均合格时仍报告歧义。先前 B 已完成的写入仍按原编号查 B 的效果。
- [ ] 在相同请求标识、不同有效输入、提供方更换、版本变化及权限变化的反例下验证原结果不会被用于另一逻辑请求。独立查证不启动任何插件，不推进维护；仅按已确认的原操作恢复机制恢复未完成的效果。
- [ ] 对照有来源的查询结果、缓存失效以及多级调用中间来源变化，验证后续派生保存核验全部实际依赖，不以调用成功代替内容新鲜度。

### 独立交付

- [ ] 用计划发布的同一独立安装包、签名参考插件及隔离 Wiki 验证上述场景；按影响范围执行相关核心和适配层测试并复核现有引用、事件及回执。完成此项才能执行任务 04 的参考关系查询整体验收；不是发布授权。
