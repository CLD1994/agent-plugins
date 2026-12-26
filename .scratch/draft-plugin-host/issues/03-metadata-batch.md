# 一次写入两页插件字段

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 通过受限接口一次修改两页的插件自有字段。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/draft/pages-and-navigation.md
  - plugins/draft/docs/spec/draft/status-and-relations.md
  - plugins/draft/docs/spec/draft/structure.md
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/authority-and-projections.md
  - plugins/draft/docs/spec/runtime/recovery.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

[任务 01](01-installed-counter.md) 已交付的安装包、真实 CLI、授权和 Wasm 执行足够支撑本任务的实验；不等待其余发布门禁或任务 02 的缓存清理。

已可通过 `draft init ROOT --experimental-yaml` 新建登记好的 YAML 隔离 Wiki，下一进程从同一登记识别页面格式。核心闭环已通过 Linux 安装包验收；普通 Wiki 沿用旧式关系。YAML 隔离 Wiki 已支持通过 `draft plugin --help` 下的实验子命令安装并主动运行签名的字段插件；已确认的插件字段写入会通知获准的只读订阅者；下一次成功查询可以补办未送达的写入。

## 实施顺序

1. **字段与来源。** 页头预留 `plugins`，先以完整插件 ID 区分所有者，再按该插件的字段名称定位记录。单个字段使用 JSON 兼容值；独立的 `{"$page": "pages/a.md"}` 是页面引用，普通同值字符串不是引用。引用的目标使用一行规范双引号标量。隔离 YAML 样本要验证字段从原文认证，移页、升降格和回收后的恢复随结构映射更新该标量；普通同名备注和其他字段应保留。
2. **两页写入与授权。** 从实际授权的读取记录提取字段依据。只读了页头时，提交用写锁内当前正文，不覆盖人的无关正文改动；完整页面读取仍绑定整页。任一页超出本次授权，或字段归属、目标页面或读取依据变化时，整批在写入第一页前拒绝。页面提交与恢复使用同一笔核心事务；插件调用状态和批次回执单独保存，按同一操作 ID 关联，不另写一次页面。
3. **标记随结构操作移动。** 复用当前结构计划的映射，只改经过认证的引用目标位置。插件停用也要改标记过的引用，普通文字与其他字段保留。先隔离验收，最后再替 YAML Wiki 开启对应的插件入口。

## 当前验收结果

页头编辑只替换本次所有者的字段值，另一插件的原文和核心页头、正文保持不变。通用写入器在现有 Wiki 写锁内重读页面和授权回调，将两页写入同一个 `plugin.metadata` 操作。实测在读集和写锁之间添加的正文能保留；完整页读取后的正文变化、其他页头变化、替换成同路径新文件、提交前撤权均拒绝。重新检查锁内已读取的页面时若发现外部变化，两页均不写。进程只写完第一页就退出后，新进程通过公开 `recover` 补齐第二页，重复恢复不改文件。

本机授权分别登记读取、修改自有字段与发布派生页。字段插件的 `metadata_read` 默认只返回获准页面中该插件自己的字段；选择读整页时，Draft 将正文也纳入复核。插件用 `metadata_update` 一次传入页面和字段清单，不指定字段所有者，也不能提交自报的读取凭据。宿主在调用核心事务前登记同一个操作 ID 和全部目标。

2026-12-18 在 Linux 安装包中验证了真实签名 Wasm：只读页头时保留提交前新增的正文，读过整页则拒绝；漏读或缺少任一页写权时两页均不写。停止在第一份落盘后，`draft plugin receipt` 用原调用 ID 返回整批未确认；`draft recover` 补齐，随后同一只读回执给出 `batch_confirmed`，不把未收到回复的插件调用改报成功。再次恢复不重写，停用插件后移页仍更新标记引用。旧格式派生页插件无法装入 YAML 隔离库。

Linux 安装包已验收通知与补办：两页改动合成一次投递，提交和本机登记写入结束后才启动订阅者。只获准读其中一页的订阅者只收该页通知，页头的标记引用不产生正文链接变更通知。缺少写权限和没有实际改动的请求不产生通知。首份落盘后退出时无成功通知；核心恢复补齐后，下次成功查询按当前页面补办一次，不重放旧通知。程序在已确认写入后、登记待办前退出，也由同一查询入口补办。插件调用或订阅者报错不改变已确认的写入结果。

此任务验收 YAML 插件字段写入的通知。普通 YAML 页面命令的通知由[任务 02](02-lifecycle-notices.md)独立验收。YAML 订阅者当前只读，不改变旧格式库的通知和派生页行为。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/metadata.py`：插件字段归属、授权和输入核对。新页头接入确定后，沿实际页面读取、`page_metadata.py`、结构 mapping 与链接闭包消费者接入通用字段和引用。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py`；给现有 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py` 增加隔离回归样本。
- 已有边界测试位于 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_boundary.py`；与通知测试共用 `plugin_support.py` 中的真实签名 Wasm 通知记录器。

## 接口与调用约定

以[隔离 YAML Wiki 的插件实验接口](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/experimental-yaml.md)为当前调用依据。请求只携带目标及候选字段；读取凭据和插件身份由宿主保存。整批只产生一项效果。

### 批量写入的执行路径

- `plugin_host/metadata.py` 解析整批请求；`host.py` 使用命令开始时的 Wiki 限额，在登记批次与首次写入前拒绝超限。新增本机 Wiki 批次配置读写，缺省 16 页，范围为 1–128 页；独立的 Wasm、输入字节与执行时限继续生效。维护者通过 `draft plugin metadata-limit --pages N --experimental --root WIKI` 保存本机上限，省略 `--pages` 则只读当前生效值。插件没有修改入口。超限诊断分别给出请求页数和有效上限，配置损坏不得回退到更宽权限或启动 Wasm。
- `metadata_records.py` 绑定 Wiki、插件、调用和整批操作 ID。执行器核对来源与各页归属后，先保存可进入核心写入的记录，再向核心交付写入计划。只读 `receipt` 不执行插件或修改文件；`recover-metadata` 在原插件运行锁内查证原批次，先核对核心证据的身份、目标和协议，不执行新调用。匹配的核心操作已确认时，仅保存批次终态；未完成时沿原核心事务恢复，不能确定时保留未确认。
- `confirmed_changes.py` 收集核心变更，`plugin_host/service.py` 按获准订阅投递。变更依据保存原写入插件身份供即时及错过通知后的补办过滤；该操作不回送给原写入插件，不阻止其他主体之后触发通知。

## 接口冻结前需要补齐的合同

| 问题 | 需要确定或验证什么 |
| --- | --- |
| 批量限制 | 每次调用最多提交一批。页数上限按 Wiki 配置；实施时确定默认值和可配范围，并保留宿主的独立运行预算。 |
| 批量回执 | 以[中断状态表](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md#批量写入在中断后如何结案)为准。 |
| 跨 Wiki 并发 | 在 A 暂停页面提交时，B 必须能用同一安装包完成独立插件写入并取得匹配回执。检查 B 的核心写入，不用更长的数据库等待时间掩盖共享锁。 |

## 步骤与验收

- [ ] 用 `test_plugin_metadata_concurrency.py` 验证登记前后、第一份落盘后、整批确认后但调用回执丢失四处断点。原进程仍能写时，恢复须报告忙；只有确证未写才返回 `not_written`。用 `test_plugin_metadata_wasm.py` 核对匹配日志的继续写入、已完成、无变化、回滚及缺证据；对错操作 ID 和不同 Wiki 一律不写。查回执零写，重复恢复不运行插件或重写页面，调用状态和批次结果独立查询。
- [ ] 在 `test_plugin_metadata_concurrency.py` 把 A 暂停在两页中间。B 用同一已安装包先完成普通核心写入，再完成独立插件批次并回查；确认 A 仍未放行。不靠提高数据库等待时间通过。

- [ ] 两个 Wiki 配置不同页数上限，提交同一份介于两者之间的批次：较低上限的库应返回请求页数与有效上限且零写，较高上限的库在权限、来源和运行预算均满足时应一次确认整批。验证省略配置时采用默认值，插件不能修改上限。

- [ ] 同一个签名插件先提交一次包含两页的批次，再提交第二批。核对首批仍只有一个可查的结果，第二批未写入，回执不把首批误报为未发生。

- [ ] 从安装包运行一个订阅页面通知且获准写两页的签名插件。确认回调能写两页；写入确认后，另一获准订阅者收到变更，写入方不因本次写入再次启动，Agent 后续的独立写入仍可触发它。另验单页写权缺失时整笔拒绝，以及确认后投递前中断、按现状补办时不把该笔写入回送给发起插件。

- [ ] 先验证 A→B 和 B→A 作为一笔操作；其他插件字段、核心字段和原始正文保持不变。目标碰撞、当前命令启动时权限不足或任何依赖无法核实，整批在写入前拒绝；正在运行的命令不热加载授权改动。
- [ ] 并发对照：仅改无关正文且证据可核实时保留新正文；改关系输入或无法证明无关时不写两页。模拟第一份写后中断，确认无成功通知，从已有恢复边界收尾，重复恢复不重复写入。
- [ ] 验证已标记路径随移动一起更新，备注里的同名路径保持不变；把插件停用后重复用例。用统一 YAML 页头的隔离样本验证。
- [ ] 接入当前可恢复写入能力，再运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_metadata_batch.py -q` 与 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_move_promotion.py -q`。若通用多页提交无法满足无部分成功，停止该切片并提出缺口，不能改用两次裸写。提交。

## Comments

2026-12-17（UTC）：从远端核验的 `1612b194993653c09ba3c3b0bb00284810e7062d` 开始，
按已授权实验范围核对现有多页边界。环境为独立 Cloud Linux x86_64、Python 3.12.14、
Wasmtime 51.0.0；样本全部通过真实 `init` 登记，机器安装与授权隔离在测试目录。

新增边界测试 6 项通过：两页核心字段和混合换行正文精确保留；成功后真实 Wasm 只收到
一次、同操作标识的四项通知；正文或关系依据变化时两页写前拒绝；首份页面写后真实进程
退出没有成功输出、通知或插件登记变化。新进程 `recover` 返回 `fixed_count=1` 和两页
路径，再次恢复为 `fixed_count=0`，页面字节、修改时间和恢复记录不变。中断后外部改动
第二页，`recover` 返回退出码 3 与 `operation.external_change`，保留较新正文和恢复证据。
停用通知插件后旧关系移页仍更新正式链接，普通文本中的原路径不变。

相关回归共 77 项通过，命令为在运行时项目目录执行
`uv run --locked pytest tests/integration/test_plugin_metadata_boundary.py tests/integration/test_plugin_notices.py tests/integration/test_move_promotion.py tests/integration/test_relation_repair.py tests/integration/test_frontmatter_diagnostics.py -q`。
三个改动的 Python 测试文件通过 Ruff、格式检查和 Pyright（0 errors / 0 warnings）。
没有修改生产代码；未重复运行全量核心、适配层、冷安装或其他平台测试。

任务保持 open：没有交付 Wasm 两页插件字段接口，也没有验证新标记引用、字段级授权、
无关正文合并或批量效果回执。这些都需要上述页头接入；本次没有扩大写入能力或改变现行
核心结果，旧关系测试不能作为这些能力已完成的证据。

2026-12-17（UTC，后续远端核对）：远端 `main` 为
`122ddb21aaf89d5de12e91e76eaaff579545244f`，YAML 总任务及相关页面、根生命周期和初始化
接口与本分支相同。`parse_frontmatter` 仍只被自身的重写函数调用，没有公开读取接入。
远端 `tests/draft-frontmatter-write-contract`（`d881236bcc683133a73d41211bfc973912f0484f`）
和 `test/draft-metadata-byte-contracts`（`d0dfc1d3f9a0c9193636c8aba16d51e07fc71aab`）
是测试改动，`dot/draft-sdd-layout`（`74f475ad83659093805f7939c3114ec9fb4895dd`）的
页面解析器亦未接入 YAML。远端没有计划所指的 YAML 归档引用；GitHub 当前开放 PR 列表
为空。没有核实到可直接采用的统一接入候选，未导入其他分支或另写 YAML 实现。
