# Steam 创意工坊如何防恶意 Mod：对 Draft 的启发

[架构讨论](plugin-event-architecture.md) · [运行时隔离](plugin-isolation-options.md) · [CLI 性能](plugin-cli-performance.md)

## 分发不是隔离

[Steamworks 创意工坊](https://partner.steamgames.com/doc/features/workshop)分别描述直接可用的开放模式和由开发团队审批的策展模式。开发者可选择对新项目和更新启用审批队列；玩家可报告，开发者与 Valve 可协作处置。开放模式还支持订阅后自动获取更新。平台治理与游戏如何装载内容是两层；官方建议不是所有已上架 Mod 均隔离或经人工审查的证据。

[Valve 给游戏开发者的安全建议](https://partner.steamgames.com/doc/features/workshop/readytouse)把加载面放在首位：游戏只识别预计的输入文件及结构，内容若只需数据便拒绝夹带可执行代码；正确处理解析与路径；需要代码时由游戏提供受限执行环境，避免直接加载任意本机代码。这是开发者职责，不是创意工坊统一代做的沙箱。

## 两类一手案例

- [Factorio Lua API](https://lua-api.factorio.com/latest/auxiliary/libraries.html)明确标准 Lua 的 `io`、`os` 等不可用，使用自己的 `package` 等。连[写文件的专用 API](https://lua-api.factorio.com/latest/classes/LuaHelpers.html)也限制到 `script-output`，体现“宿主只开放游戏所需动作”。Factorio 的设计在此作运行模型参考，不当作 Steam 创意工坊的统一机制，也不是无漏洞证明。
- [《城市：天际线》一代开发团队在 Steam 的公告](https://store.steampowered.com/news/posts/?appids=255710&enddate=1647007518&feed=steam_community_announcements)：下架可在玩家不知情时从创意工坊外更新其他 Mod 的条目，官方明确将其视为潜在风险，不把该案例写成已经证实传播病毒。另一个[《城市：天际线》二代官方通报](https://www.paradoxinteractive.com/games/cities-skylines-ii/news/traffic-breach-statement)是 **Paradox Mods** 而非创意工坊：常规扫描并未阻止一次有问题的更新分发，官方随后移除。这是跨平台反例，不归因给 Steam。

## Draft 建议：按风险少开放一层是一层

1. **数据包优先。** 声明、模板和固定动作映射用受约束的数据格式；安装只读清单、验证类型/路径/大小和版本，不执行构建钩子、不导入代码。模板不允许任意表达式、文件或 URL 读取。够用的声明型扩展交给核心解释，不加载 Wasmtime。
2. **需要自行计算再用受限代码。** 可编程插件通过已授权的宿主能力读写，运行时不默认映射整个 Wiki，不允许自更新、拉取并执行其他代码或直接加载本机库；网络与文件权限不从下载、安装或可见度隐含出来。仍需限制资源，防止一个意外死循环拖垮短进程。
3. **版本可撤回，不把订阅当永久授权。** 建议锁定版本与内容摘要（识别具体包，不证明安全或作者身份）；升级由管理入口从允许来源暂存，权限变化显式再确认，校验通过才切换，保留上一已知版本与本地停用。已知问题可拒载具体版本；不要求常态命令联网拉取撤回列表。需要撤回的版本不得通过普通回滚重新启用。

对照建议，不默认建设市场、审核系统、扫描服务或自动升级，也不因采用发行治理而放弃运行时权限隔离。新验收反例：声明包夹带可执行文件、升级多要联网权限、禁用后仍尝试挂载、回滚指向已撤回版本。只验证合成包，不在现用环境安装可疑 Mod。
