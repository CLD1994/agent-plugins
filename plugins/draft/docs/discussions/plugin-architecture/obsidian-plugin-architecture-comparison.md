# Obsidian 插件架构对照

2026-12-17 · [隔离选型](plugin-isolation-options/plugin-isolation-options.md) · [Draft 事件架构](plugin-architecture.md)

## Obsidian 的实际选择

- **直接扩展宿主。** 官方样板用 TypeScript / esbuild 打包为 CommonJS `main.js`；这不要求所有插件都用 TypeScript 或 esbuild。插件通过 `obsidian` API 扩展 UI、命令、库和工作区。桌面可以用 Node.js / Electron API；移动端没有这些 API，依赖它们的插件应声明 `isDesktopOnly`。`minAppVersion` 是兼容性要求，不是权限授权。[官方样板](https://github.com/obsidianmd/obsidian-sample-plugin) · [移动开发](https://docs.obsidian.md/plugins/mobile) · [清单](https://docs.obsidian.md/manifest)
- **应用管理注册和清理。** `onload` 注册事件或命令；经 `registerEvent`、`registerInterval`、`registerDomEvent` 注册的资源由宿主卸载清理；自行创建的资源可能还要显式清理。对依赖工作区初始化的事件，官方建议等 `onLayoutReady` 再订阅，并避免在启动时做重活。[生命周期](https://docs.obsidian.md/plugins/guides/lifecycle-management) · [加载性能](https://docs.obsidian.md/plugins/guides/load-time)
- **信任和发布治理，而非逐插件运行时沙箱。** 受限模式关闭第三方插件运行；启用后，官方明确插件继承应用的访问权限，不可靠地按插件限制权限。社区目录每版本自动扫描，并对热门、精选和被举报的插件继续人工审核。评分、源码检查、发布资产和构建验证能提供可审查性，但不能缩小已运行代码的权限。[插件安全](https://obsidian.md/help/Extending%20Obsidian/Plugin%20security) · [目录发布管理](https://docs.obsidian.md/community-directory/manage-entry)

我倾向于把这一选择理解为：驻留编辑器优先降低插件接入 UI 和工作区的成本，安全主要靠是否启用和发布治理。这是对公开行为的推断，不是 Obsidian 团队放弃其他运行时的历史理由。

## Draft 怎么借鉴

保留简明清单、兼容版本、统一事件注册，以及宿主拥有的清理和按需初始化。把社区目录视为后续分发补充，不当作安全边界。与 Obsidian 不同，Draft CLI 不常驻：安装及检查清单不启动插件，已确认的操作发生后才分派，调用结束释放资源。**不照搬启用后继承整个应用权限，也不照搬长期订阅常驻内存。**

例如 Obsidian 插件可在工作区就绪后订阅 Vault 事件并自行写文件；Draft 结论汇总插件应只接收已授权数据、返回候选，由 Draft 校验和写回。这个对照支持保留受限运行时方向，并不单独证明 Wasmtime 胜过 Luau、Wasmi 或 WAMR。没有修改运行时或正式规格。
