# 插件宿主对照现行提案的复查

2026 年 12 月 19 日。对照提案分支 `cbc4ab8`、开发分支 `3834f47` 与安装包 SHA-256 `3e607145866439b4f76adcdcdb22fb1e0b8f60ed2bd7793b771b441f617bead5`。提案分支已全部进入开发分支；以下差异不是两个分支落了文档。先前的三环境通过记录仍有效，但不足以证明当前提案的每条规则都已经满足。

## 已在候选包复现的两处行为差异

### 1. 查询范围有交集，Draft 却拒绝整次查询

[技术设计](https://github.com/CLD1994/agent-plugins/blob/cbc4ab8d12f9f11ac8a5791bcdb30f11053f44f9/plugins/draft/docs/proposals/plugin-host-interface/design.md#L77-L81)要求按请求范围及双方读取权限的交集执行。用同一 YAML 样本中的两个页面验证：调用方查 `pages/` 并能读整个目录；提供方只获准读 `pages/public.md`。应当还能查询这一个共有页面。实际返回 `unavailable`。签名 Wasm 对照中，期待 `ok` 的用例失败，期待 `unavailable` 的用例通过。[当前实现](https://github.com/CLD1994/agent-plugins/blob/3834f475d0c0c731e366567427ad45d9867bdcb4/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/capabilities.py#L22-L82)先要求双方都能读请求的整个路径，没计算获准的子范围。已有用例是“请求恰好等于允许的单页范围”，没覆盖这个场景。本次复现的是少返回应有数据，不是越权读取。

### 2. 一次未查成的关系查询没记入发布依据

[技术设计](https://github.com/CLD1994/agent-plugins/blob/cbc4ab8d12f9f11ac8a5791bcdb30f11053f44f9/plugins/draft/docs/proposals/plugin-host-interface/design.md#L70-L81)要求区分没有提供方与无法核实，并在把已有汇总作为当前结果前核实关联的提供方及依据。[查询代码](https://github.com/CLD1994/agent-plugins/blob/3834f475d0c0c731e366567427ad45d9867bdcb4/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/capability_execution.py#L58-L105)记录正常查询和 `absent`，但 `unavailable` 等未完成的尝试不进入证据；[读取当前派生页](https://github.com/CLD1994/agent-plugins/blob/3834f475d0c0c731e366567427ad45d9867bdcb4/plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/current_publication.py#L92-L115)只校验留下来的查询。

实际使用一个允许降级的签名样本：停用原关系提供方后，插件生成基础汇总；不再编辑任何页面，只恢复提供方；用 `read-derived` 请求最新结果，它直接返回旧基础汇总、`refreshed: false`，没有运行刷新。现有参考用例在提供方停用时自行拒绝生成，因此没有覆盖上述组合。宿主不必猜插件业务含义，但需要保留查询曾经不可用的事实。下一步应验收提供方恢复后的重新核对，而不是禁止所有基础输出。

## 规格、计划与公开范围

[提案](https://github.com/CLD1994/agent-plugins/blob/cbc4ab8d12f9f11ac8a5791bcdb30f11053f44f9/plugins/draft/docs/proposals/plugin-host-interface/proposal.md#首版交付范围)把接入接口作为首版交付；[路线图](https://github.com/CLD1994/agent-plugins/blob/cbc4ab8d12f9f11ac8a5791bcdb30f11053f44f9/.scratch/draft-plugin-host/map.md#等人确认的产品边界)仍把不同 Wiki 根的支持范围和接口冻结留待确认。实际候选包有公开命令和 Wasm 接口可供实验，并非没有实现；但在已登记 YAML 样本上，`draft plugin commands` 不带 `--experimental` 返回退出码 2 和 `plugin.experimental_required`，带开关返回 0。不能把“实验入口在三种环境可用”直接写成“正式公开接口已冻结”。是否立即冻结接口，以及普通 Markdown 根支持哪些插件操作，是产品边界，不靠移除开关来补齐。

## 结论与后续验收

仍可确认命令授权快照、维护总预算、两页字段原批次恢复、六类通知、授权接管、真实隔离回收和普通 Markdown 兼容的已有验收结果。此次只复查，没有改运行时代码或现用安装。

不建议把该候选标为“已完全符合提案”并合回提案分支。先把两条经复现的场景补入提案分支相应任务，再同步开发，验证同一个候选包能通过这两条用例及原门禁；在对外宣布首版前，单独确认普通 Markdown 根的插件支持与接口发布状态。
