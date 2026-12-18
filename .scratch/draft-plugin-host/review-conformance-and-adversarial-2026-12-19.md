# Draft 插件宿主：提案符合性与对抗审查

**结论：实验候选实现了这轮功能，但尚不完全符合首版正式提案，不建议冻结接口。** 评审基线为 [提案 `10771e1`](https://github.com/CLD1994/agent-plugins/blob/10771e1bf8c4cdd69957baa47363dab2c4b8c3de/plugins/draft/docs/proposals/plugin-host-interface/proposal.md) 和 [开发分支 `ad4daa4`](https://github.com/CLD1994/agent-plugins/commit/ad4daa4d1b48183c0efe2074524664c6f51b3e11)；开发分支包含提案提交。评审根据规格、真实入口源码和既有证据，未运行攻击样本、未改运行代码或生产配置。

## 逐项核对

| 提案承诺 | 当前判断 |
| --- | --- |
| 正式接口只服务已登记 YAML Wiki，旧格式维持核心行为 | **正式入口未交付。** [命令入口](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/cli.py#L121-L135)仍要求实验开关，[登记判定](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/registry.py#L65-L76)拒绝未登记和未启用的 YAML，但接纳已登记旧格式；[核心自动入口](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/cli.py#L1663-L1684)也纳入旧格式。不能直接把当前门槛作为正式门槛。旧核心回收等既有动作不应被误删。 |
| 安装、启用和授权分别执行；发现不运行插件 | **实验路径通过常规验收。** 三种来源共享已签名材料和独立公钥，初装停用。安装登记与安装回执同事务。授权文件与卸载的跨存储中断另未闭合，见下文。 |
| 四组宿主能力；页面变更通知、按需启动、回收补办 | **实验路径已接入。** [宿主导入](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/runner.py#L237-L262)包含读、写、能力与通知、回收。既有同包证据涵盖两页字段、关系汇总、通知归并与隔离回收。最新候选重新验证了显式刷新、保留合格查询触发及 shell 读文件不触发；这不是正式四组接口逐项冻结验收。 |
| Agent 直接读文件；显式调用只返回可查证效果；查证和恢复独立 | **最新实验行为符合。** 以[最新验收](acceptance-install-and-refresh-2026-12-19.md)为准。旧实验的两类未确认操作在新候选的实验入口可查证、恢复；未证明移除实验入口或更换 ABI 后仍能查证。需要恢复未确认发布时仍核实当前授权。 |
| Git/npm 来源固定、同请求不换来源、失败不覆盖其他升级 | **部分符合。** 隔离测试通过移动 Git 标签、npm 完整性及安装回执丢失对照；远端升级检查旧摘要，本地升级仍可省略。没有用已核验的公网发布方走完整条链路，也没有证明真实并发换包用例，不能把错误摘要拒绝写成并发已验收。 |
| 机器输出、错误与 Wasm 接口可供第三方稳定使用；同一正式包三环境验收 | **未闭合。** [接口清单](https://github.com/CLD1994/agent-plugins/blob/10771e1bf8c4cdd69957baa47363dab2c4b8c3de/plugins/draft/docs/proposals/plugin-host-interface/specs/stable-interface-review.md)和[任务 12](issues/12-stable-interface-review.md)仍待冻结。最新记录对应源码 `0d38451` 和 wheel `eef3bbc…`；云端 Linux 有核心回归，WSL2 / Dev Container 有同包专项，不是三个环境完整的正式门禁。原生 Windows ARM64、业务插件正式发布和生产 Wiki 迁移不在本提案范围。 |

## 对抗审查结果

1. **P1：本地包能覆盖一次获准后已发生的升级。** [安装入口](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/installation.py#L72-L98)仅在远端路径要求预期摘要；[登记比较](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/registry.py#L272-L295)在未提供摘要时允许替换。两次分别基于同一旧包获准的本地升级，写入会依次成功，数据库串行不等于审批仍有效。把旧摘要作为所有替换的提交前提，维持现有相同包幂等行为；对两次普通签名版本升级验第二次在首次提交后拒绝，旧授权不改变。同时核查三种来源的共同入口。
2. **P1：安装提交没有绑定申请时所指的 Wiki。** [来源层](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/installation.py#L72-L125)先读取 Wiki 身份；本地路径未再次核对，远端虽复核一次，但[登记层](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/registry.py#L241-L265)重新求身份而不接受原值。若准备期间发生正常目录替换或重登记，来源记录和登记可能不再对应。同一操作应携带最初身份，登记时拒绝不同对象，不自动改绑；用隔离副本模拟维护者替换目录，验两个 Wiki 都没有意外安装、授权或成功回执。由代码路径推导，未做复现。
3. **P1：卸载中断仍可能留下半完成状态。** [卸载](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/registry.py#L349-L366)先清授权文件，再删 SQLite 登记。进程在两者之间退出，可以留下登记仍启用但授权已清的状态；安装事务中的成功回执不覆盖卸载。应给卸载定义可只读识别的过渡和结案证据，恢复只向前完成卸载，不重新授予权限；再核对授权写入确认和初装中断的同类边界。没有证据表明这会恢复旧权限。
4. **P2：Git 读取的三个文件有限额，整个获取过程没有同等约束。** [Git 获取](https://github.com/CLD1994/agent-plugins/blob/ad4daa4d1b48183c0efe2074524664c6f51b3e11/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/install_sources.py#L194-L230)先取对象再检查文件大小；浅取与过滤是传输优化，不等于本地下载或暂存配额。现有子进程超时也未形成整个安装的统一预算。为获取阶段定义时间、临时存储和错误输出边界，覆盖 Git 及 npm；用普通大仓库或慢来源核对提前拒绝、没有登记、能够清理。这个问题属于可用性，不是签名校验失效。

## 修复次序与门禁

先在提案分支确定统一正式根门禁与旧实验查证出口，以及卸载过渡的可观察状态。再把这些决定合入开发分支，先针对升级、Wiki 身份、卸载中断加入隔离业务回归，修复后审视所有安装来源以及停用、授权、查证和恢复的相邻入口。获取预算可独立交付。正式冻结前用一个确定摘要的包验三环境：登记 YAML 正向、旧格式和未登记根反向、旧核心回归；正常导入和发布失败、输出丢失、旧回执、重复请求分别对照，不把一次专项验收当成全门禁。
