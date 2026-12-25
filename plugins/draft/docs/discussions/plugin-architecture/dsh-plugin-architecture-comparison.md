# DSH 插件方案对 Draft 的可借鉴边界

[Draft 架构讨论](plugin-architecture.md) · [隔离候选](plugin-isolation-options/plugin-isolation-options.md) · [轻量验收](plugin-isolation-options/plugin-cli-performance.md)

2026-12-17 只读核对 DeepSeek Harness 官方 `master` 固定提交 `d87fa15ef2c744cab21b4684eb7bd3d882c36a39`，并核对第三方鱼插件 v0.19.58 的分发声明。不是对某台电脑的旧版安装或实际延迟的测试。

| Draft 需求 | DSH 的做法 | 判断 |
| --- | --- | --- |
| 第三方独立分发，配置和启用分离 | profile 叠加 npm bundle 的 Cordis 配置；插件管理器区分安装、选择、应用；安装和启动检查声明的 DSH 兼容范围。[插件管理源码文档](https://github.com/deepseek-ai/deepseek-harness/blob/d87fa15ef2c744cab21b4684eb7bd3d882c36a39/packages/boot/plugin-manager/README.md#version-compatibility-and-exemptions) | 借用数据声明、兼容预检与明确状态，不照搬可执行 YAML 或 npm 构建脚本。 |
| Hook 生命周期和权限边界 | 挂载贡献的注册随卸载撤销；原生 hook 是 Cordis 插件直接注册拦截点，某些 hook 可以允许或否决工具执行。[架构](https://github.com/deepseek-ai/deepseek-harness/blob/d87fa15ef2c744cab21b4684eb7bd3d882c36a39/docs/architecture.md) · [扩展手册](https://github.com/deepseek-ai/deepseek-harness/blob/d87fa15ef2c744cab21b4684eb7bd3d882c36a39/docs/cookbook/extension-cookbook.md) | 借鉴注册随上下文自动释放、区分观察通知与拦截。Draft 的回收通知在业务提交后，不开放通用否决或改写事务接口。 |
| 第三方宿主代码默认受限 | 官方明确安装的 Host 插件在宿主同一进程运行，不在 workspace sandbox 内。插件管理操作的审批及工具/子进程沙箱不是插件代码沙箱。[插件管理器](https://github.com/deepseek-ai/deepseek-harness/blob/d87fa15ef2c744cab21b4684eb7bd3d882c36a39/packages/boot/plugin-manager/README.md#use-this-package) | **不满足**。可借鉴按层授权，但不能把安装审批、接口声明或 Node 模块名字当作强制权限隔离。 |
| 快速的一次性 CLI | 官方 boot 组合 profile 和 patches，再启动所选组合的插件；headless 默认不启用 HMR。[启动文档](https://github.com/deepseek-ai/deepseek-harness/blob/d87fa15ef2c744cab21b4684eb7bd3d882c36a39/packages/boot/app-boot/README.md) · [热加载文档](https://github.com/deepseek-ai/deepseek-harness/blob/d87fa15ef2c744cab21b4684eb7bd3d882c36a39/packages/boot/hmr/README.md) | 配置筛选和关闭 HMR 可借鉴。未见证据表明匹配事件前零运行时加载，不足以替代 Draft 的端到端基准。 |
| 跨进程协议和懒启动 | TypeScript SDK 首次使用时才启动 dsh 子进程，通过 stdio JSON-RPC 握手，关闭时负责收尾。[SDK 客户端](https://github.com/deepseek-ai/deepseek-harness/blob/d87fa15ef2c744cab21b4684eb7bd3d882c36a39/packages/sdk/client/README.md) | 借鉴握手、超时与关闭所有权。它隔开的是 SDK 调用方和完整 DSH，不是把每个业务插件装进独立沙箱。 |

[鱼插件的配置入口](https://github.com/Britneycode/dsh-fish-soul/blob/a7895b8998a553d924348b9645b36c8779a46d76/cordis.patch.yml)只是把 npm 插件行插入 profile，[包声明](https://github.com/Britneycode/dsh-fish-soul/blob/a7895b8998a553d924348b9645b36c8779a46d76/package.json)明确宿主入口和 bundle patch；这是发布/挂载案例，不是默认权限隔离案例。

## 对 Draft 的建议

借 DSH 的生命周期词汇，但用更窄的边界：安装时只解析并验证数据清单，不执行插件；启用时校验版本和按库授予的能力；命令只在命中事件且需要处理时创建受限调用；完成或超时由宿主收尾。预演和 Check 不调用回收插件。无需复制 HMR、依赖注入树和「整个应用由插件拼成」的启动模型。Wasmtime 仍是待验证候选，DSH SDK 的协议设计可以与它一起使用，但不能用 stdio 或普通子进程替代隔离。
