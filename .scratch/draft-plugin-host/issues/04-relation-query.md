# 按能力查询关系并生成汇总

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 提供受控关系能力查询与可验证的可选增强。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/delivery.md
  - plugins/draft/docs/spec/operations/requests.md
  - plugins/draft/docs/spec/operations/execution.md
  - plugins/draft/docs/spec/operations/results.md
Parent: .scratch/draft-plugin-host/map.md

## 依赖

Blocked by:
- [验证六类变更通知与插件启停](02-lifecycle-notices.md)：等待其公开入口与整条验收条件通过。
- [一次写入两页插件字段](03-metadata-batch.md)：等待其公开入口与整条验收条件通过。

## 文件

- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/capabilities.py`：按公开能力与版本发现、转交和保留查询证据；修改现有 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/service.py`：在同一次写入内归集核心事件与已核实的关系事件。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_relation_summary.py`、`plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/relations/` 与 `plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/summary/`：可独立构建的参考提供方和调用方。

## 接口与调用约定

当前独立切片提供以下内部实验接口，类型定义在 `plugin_host/contracts.py`：

- `discover_capability(wiki: Path, caller: str, interface: CapabilityInterface, scope: str) -> CapabilityResolution`：只读发现，不执行插件。
- `select_capability(wiki: Path, caller: str, interface: CapabilityInterface, scope: str, provider: str | None) -> None`：保存本机选择；`None` 清除选择。

运行期请求含能力名、接口主版本、查询范围；结果带可核查来源，
并区分不存在、歧义、不可用、成功空结果、成功有结果。转交上下文须记录是否在提供方执行中，
阻止继续下一跳；当前发现结果不能替代执行时的复核。

### 受限查询的执行合同

先用独立 Wasm 样本完成一次真实查询，再接同一 YAML Wiki 的扩展汇总。调用方使用 `capability_query(request_ptr, request_len, out_ptr, out_capacity)`：请求是包含 `name`、`major`、`scope` 和 `arguments` 的 JSON；`arguments` 按提供方公开命令校验。回复区分 `absent`、`unavailable`、`ambiguous`、`ok` 和 `failed`；核实成功但没有命中由 `ok` 的空结果表示，不拿失败当空。

提供方是一次只读受限调用，沿用调用方的剩余时间和单跳规则。宿主在任何页面或索引数据返回给提供方之前，按本次调用双方授权和请求范围检查。提供方可用 `capability_result(ptr, len)` 返回一份 JSON，不能在该查询入口写页面、发通知或发起另一条查询。调用返回前记录提供方身份、安装包摘要和实际读取的证据。消费查询结果的写入在最终提交时再验证有效提供方、授权、来源以及当前目标归属；不能验证时拒绝旧结果。宿主不把提供方失败或记忆中的缓存伪装成查询成功。

在同一个受管理 YAML Wiki 用公开入口建立 A/B 两页，写正反关系，按授权查询，再生成并发布含关系的汇总。无提供方时验基础版；提供方已启用却失败时，不伪装成已核实无质疑。把这套夹具交给任务 06 使用，不能分开用旧格式的发布测试与 YAML 的写入测试拼出通过结论。

### 同一次页面写入的通知归并

事件生产者声明可发的事件名，订阅者声明要接收的事件；Draft 不根据插件名称分派。对同一笔核心写入先尝试带事件生产能力的处理者，按写入 ID 收集已核实的定位通知，再把核心通知与补充通知合在一起交给其余订阅者。验证同一个同时订阅页面与关系变更的汇总插件只启动一次；生产者超时或失败时已保存页面不回滚，后来按现状补办。第一轮定向测试至少覆盖有事件、关系没变化、生产者失败和重复提出已确认事件，不用静态查询验收代替。

#### 实验通知接口与补办

- 在 `RuntimeDeclaration` 增加签名清单字段 `publishes_notices`。域事件名为 `NAME@MAJOR`，与同名公开能力的主版本绑定；只有声明发布且拥有该能力 `grant --provide NAME@MAJOR` 的插件才可发布。核心六类通知的名称与格式不变，域事件不混入核心类型。接收方在 `subscriptions` 登记事件名，并继续受路径读权约束。
- 在 Wasm 宿主开放 `emit_notice(name_ptr, name_len, path_ptr, path_len)`。只接收当前已确认通知中、插件实际读取并获准的页面；不接受自填操作编号、正文或外部路径。以宿主所持有的操作 ID 归并。插件运行和调用结果确认成功后才转交本次生成的域事件，失败不把半成品发出去。
- 在 `service.dispatch_notices` 为同一次核心变更归并定位通知。宿主按清单中域事件的生产与订阅关系排序，可确认结果的生产者先运行；每个接收者最多运行一次，拿到所有匹配的核心和域事件。无法排出的循环不递归执行；保留待办按现状补办。只订阅域事件的潜在接收者先登记为同一操作的候选待办；即时确认没有匹配域事件时仅取消这笔待办，不影响后来登记的代次。
- 在 `test_plugin_relation_notices.py` 用真实签名 Wasm 验一次收到核心加域事件、其他路径不可见、未授权不能发布、生产者失败或中断后下一次合格查询补办，以及无需回送本次写入的原插件。记录 Linux 安装包的结果；用同一最终包复跑时才进入 06 门禁。

## 步骤与验收

- [ ] 两个提供方能提供同一版本而未选定时返回歧义；已选提供方更换不改调用方代码。验证越权范围和被停用的提供方不能返回数据；提供方仍可读获准页头，但嵌套插件查询拒绝，不启动第三个插件。

  当前独立实施范围是这一项的静态发现、选择及授权。基线为
  `f28366f845eea7eda8349322457cb6806568d82f`，只在已登记隔离 Wiki 使用实验入口。
  不改页头协议，也不改变本任务整体对 02、03 的依赖。

  - `contracts.py` 增加能力名与正整数主版本、提供入口和发现状态；
    `capability_declarations.py` 解析签名清单的可选 `uses`、`provides`。
    清单声明不自动授权；重复、非法版本和不存在的入口拒绝安装。
  - `registry.py` 在本机按 Wiki、完整插件身份记录 `use` / `provide` 授权。
    `capabilities.py` 实现上述发现与选择接口；选择仅保存于本机，
    不能扩大授权。撤销清空能力授权，卸载清空该插件的授权与它作调用方的选择。
  - `cli.py` 增加 `capabilities`、`select-capability` 和 `grant --use/--provide`。
    发现使用同一只读登记快照；核对调用方声明、启用和授权，以及双方对所请求页面范围
    的读取权限。只列符合条件的提供方，不读取页面、不导入 Wasmtime、不创建调用回执或维护待办。
  - 一个符合提供方可用；多个符合且没有选择时报告 `ambiguous`；没有兼容声明时为
    `absent`；兼容提供方不可用或原选择失效时为 `unavailable`，不回退猜选另一方。
    这些是发现结果，不是查询成功或查询空结果。选择必须给完整提供方身份，清除选择后重新发现。
  - `test_plugin_capabilities.py` 用实际 CLI、签名 Wasm 包和隔离本机登记验收：
    两个提供方、主版本隔离、替换选择、停用/撤权/卸载重装、另一 Wiki、签名篡改、
    范围越权和静态入口不执行插件。单元测试覆盖清单编码的非法分区。

  单层执行仍需接通双方上下文和结果依据：当前 `HostSession` 只携带一个插件身份，
  `authorize` 只核对该插件，`publish` 只复核它的读取集合。若调用方仅能读 `pages/public`，
  提供方能读 `pages`，直接复用现有调度会让提供方把私有页内容带回；反过来直接缩减提供方
  权限又会改变目标规格中插件使用全部有效授权的规则。后续需让宿主核验返回数据的可见范围、
  关联双方授权及提供方版本/选择、传播来源依据到发布复核，并在解析下一提供方前拒绝第二跳。
  不能只用固定返回值证明上述规则已经成立；本切片不开放插件间执行入口。
  可先评审按本次实际读取集合核验返回权限的方案：提供方保留自身授权，宿主在返回前确认
  所有数据来源都处于调用方范围；读到范围外来源则拒绝返回。若提供方使用自己的设置或缓存，
  仍需记录并核验其来源，不能用缓存文件所在位置推定内容可见。执行上下文还需携带提供方标记、
  共同截止时间及可传给发布阶段的依据。这是待实现方案，不是已经冻结的结果协议。

- [ ] 固定样本 A 已确认、B 质疑 A：核实有质疑、核实为空、没有关系能力、能力故障分别验。无关系能力时基础版可用；已启用却查不成不冒充无质疑。页头字节未变但权限、提供方或证据失效，不返回旧增强汇总作为最新。
- [ ] 验证核心通知驱动关系插件、关系插件发布已核实的事件，汇总只接一次归集投递；收到一次事件后再用查询拿最新来源。限时未完成，保住正文并下次按现状补办。显式读取核实当前结果时不重写；必须刷新则写回确认后才返回，失败不返回正文。
- [ ] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_relation_summary.py -q`；把无提供方和有提供方的实现分别以公开入口在隔离 Wiki 验收，提交。
- [ ] **验收授权交集。** 用同一签名 Wasm 查询请求覆盖两页的目录；调用方和提供方分别授权，交集仅有一页。签名提供方通过公共接口列出页面，结果恰好包含共有页。交换哪一方的权限较窄再验一次。双方范围完全不相交时，不运行提供方、不返回已核实的空结果。用旧候选包和修订后安装包执行同一断言。

## Comments

- 2026-12-17，Cloud Codex / Linux x86_64 / Python 3.12.14 / Wasmtime 51.0.0：
  按蓝度授权从上述基线实施第一项中不依赖页头的静态切片。新增真实 CLI 验收在
  `tests/integration/test_plugin_capabilities.py`，纯声明解析在
  `tests/unit/test_plugin_capabilities.py`；样本及实验命令说明见
  [能力样本 README](../../../plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/capabilities/README.md)。
  独立验证 57 项通过。整体关系查询、单层执行、第二跳拒绝、来源证据失效及汇总通知仍未验收，
  原步骤保持未勾选。YAML 协议决定仍归任务 03 和页头计划，本次没有实现或启用格式切换。
  核心单元测试 1,082 项及 2 个子测试通过；现有插件集成回归 120 项通过（计数器、清单、
  生命周期、通知、维护、设置、多页边界、Linux 回收适配器）。
  `test_plugin_distribution.py -m network` 1 项通过：从新构建的同一 wheel、冷 uv 缓存和
  隔离本机状态验收原计数器真实 Wasm、设置以及新增能力发现/选择，核对实际导入来自
  `site-packages`。`plugin_host` 与相关测试的 Ruff、格式和 Pyright 检查通过。
  本轮未执行全仓发布门禁；Linux 上的独立发现验收不代表其他平台或任务 04 整体完成。

## 参考插件验收补充

- [ ] 参考关系插件把正反关系分别保存在两页自有字段中；通过任务 03 的通用批量接口验证整批写入、移动标记路径与并发改正文。
- [ ] 汇总参考插件分别在无能力提供方、查证成功但无匹配关系、确有关系、查询失败及来源证据失效时工作；无提供方仍可生成基础结果，不把没有关系能力或查询失败表达成没有质疑。
- [ ] 在同一次核心写入后，让关系参考插件确认变化并发出获准的事件；验证订阅者合并收到相关通知一次，无变化时不造事件。只需检验宿主公开机制，不交付关系或汇总产品功能。
