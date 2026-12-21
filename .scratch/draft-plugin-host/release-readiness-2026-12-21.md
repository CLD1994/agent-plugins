# Draft 插件宿主首版发布复核

2026 年 12 月 21 日。对照[提案分支 `70ed266`](https://github.com/CLD1994/agent-plugins/tree/70ed2661514d1cf3e92a7e71759a4ea3d9a2ddf2)的提案、目标规格和技术设计，以及[任务 11–13](map.md)。核实的应用代码固定为 [`64db340`](https://github.com/CLD1994/agent-plugins/commit/64db3401894446a03fbac912684884f6e3a8e240)， wheel SHA-256 为 `2eb146bb5c15a632f07ad41a29ffd18032ffb59ca78995334f9906b025f57d1e`。补充用例 [`39ffecc`](https://github.com/CLD1994/agent-plugins/commit/39ffecc8aa1fdebf52452bce5b99ec492867c72a)只改测试；云端直接运行同一已安装包，5 项通过。

**结论：核心发布行为核对通过；暂不冻结或发布。** 对外说明和 CLI 帮助仍有需要收口的地方。已验证的包未变，不重新执行全量测试。

## 行为与证据

| 发布条件 | 对照与可核验的证据 |
| --- | --- |
| 首版只在已登记 YAML Wiki 运行正式包 | `test_plugin_root_admission.py` 和 `test_plugin_abi_channels.py` 核对显式调用、自动调度与反例。安装、主动运行和核心自动调度均选择正式 `draft_1`；实验包不进入核心调度。旧 Wiki 保留正文、链接、已有关系和原内置系统回收查证，不迁移生产库。 |
| 独立安装及管理 | 三种来源从同一签名包得到同一身份与摘要，初装停用；正式安装和只读查询在三个环境实测。`test_plugin_install_sources.py` 核对固定来源、归档校验、预期旧摘要与安装回执。临时 Git 和测试 npm 来源足以验证公开机制，不证明登录型公网源。 |
| 发现、授权、启停、接管和升级 | 正式和实验管理分流；帮助、发现与只读回执不启动 Wasm。另用同一包从两个入口复验接管：无批准拒绝、内容改变拒绝、获准范围内保留页头和标题；同请求号改条件拒绝。明确升级才能替换原包，保持已批准范围；回滚不恢复撤销过的授权。证据见 `test_plugin_management_contract.py`、`test_plugin_capabilities.py`。 |
| 两页字段、当前正文与关系通知 | `test_plugin_metadata_wasm.py`、`test_plugin_metadata_batch.py` 及跨版本恢复覆盖同批两页、限额、第二批拒绝、部分写入、保留无关正文、依据变化整批停止。正式关系样本仅修正文时仍有页面通知，不冒充关系变化；真实关系变更与核心通知关联，同一次写入的订阅方只运行一次。 |
| 能力查证和独立汇总 | [早期失败对照](acceptance-contract-2026-12-19.md#关系查询和汇总的复验)给出目录权限交集与提供方恢复为何会失败；现包的 `test_plugin_scoped_query.py`、`test_plugin_relation_summary.py` 通过。获准范围按双方交集读取；确实没有关系能力可产基础汇总，失败不等于确认为空；提供方恢复后重新查证。Shell 读文件不会触发插件，主动刷新只返回实际效果。 |
| 六类核心通知、同库同插件互斥和按现状补办 | `test_plugin_host_release.py` 从已安装包实测新增、更新、移页、回收、恢复和链接更新；`test_plugin_maintenance.py` 核对忙时不重复启动、不同库相互独立和下一次按现状补办。插件失败不撤销核心保存。 |
| 交接、旧回执、卸载恢复 | `test_plugin_delegated_handoff.py` 用隔离 Freedesktop 回收站实测接收，加断点确认已接收待收尾或证据不足时不重送；回执查询不重新执行。批量、发布和卸载另有独立跨版本或中断证据。旧卸载收尾不触碰重装的授权。 |
| 分发和广覆盖质量门禁 | [同包验收](progress.md#正式安装包同包验收)：云端插件专项 127 项，WSL2 与 Dev Container 各 95 项；云端核心单元 1,160 项及 2 个子测试，云端非联网核心集成 1,744 项，核心与适配层静态检查通过。两处夹具修正不改变生产超时或 wheel；不把三环境重叠用例当成不同功能点。 |

## 发布前还要做的事

1. **让帮助正确区分正式入口与兼容入口。** 当前 `draft plugin --help` 仍把安装、启停、授权等显示为「实验插件入口」，但实际不带参数即可走正式接口。这会误导 Agent 给正式包选实验接口。改正命令帮助和参数说明，覆盖裸目录的帮助不接触 Wiki 或启动 Wasm。不要改变命令、返回格式、旧库行为或已有参数的兼容性。
2. **明确新库的准备步骤与首版公开契约。** 插件安装不需要 `--experimental`，但目前从空目录建立受支持的 YAML Wiki，走显式的 `draft init ROOT --experimental-yaml`。首版说明应把准备 Wiki 与安装插件分开，说明这个参数只决定新库的页头格式，不迁移旧库。把[接口评审](../../plugins/draft/docs/proposals/plugin-host-interface/specs/stable-interface-review.md)里的候选行为整理成可引用的公开命令、输出、失败和恢复边界，不承诺尚未评审的内部字段。帮助修正后候选包摘要会变化，需要重验实际改动和发布包装，不能沿用旧包摘要宣称新包已验收。

原生 Windows ARM64、生产 Wiki 迁移、业务插件发版和公网认证均不以本记录为通过或发布授权。没有合并提案分支、发布或替换日用版。
