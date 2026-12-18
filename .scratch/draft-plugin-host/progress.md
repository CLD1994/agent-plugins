# Draft 插件宿主开发进度

[执行计划](map.md) · [实验接口](../../plugins/draft/docs/proposals/plugin-host-interface/specs/experimental-yaml.md)

本页在开发分支 `dot/draft-plugin-host-dev` 维护。提案、设计、规格及计划在 `dot/draft-plugin-host` 维护，由开发分支合入。父分支为 `dot/draft-wiki-cli`。本页记录实现与验收，不补写或改变行为契约。

## 当前接续

受管理 Wiki 的首版验收以统一 YAML 页头为准。已将提案分支的文档合入；实际安装及 Wiki 内容未改。已确认可写订阅不接收自己本次写入的通知；每次调用最多写一批。单批页数上限由维护者按 Wiki 配置，超限整笔在写入前拒绝。批量回执恢复规则已定义；授权改为由新命令读取本机配置，跨 Wiki 独立提交列入验收。下一步设计文件化状态切片并先验同库权限和两库并发。

## 已通过的验收

| 任务 | 已验证的范围 | 还不能据此认定完成的范围 |
| --- | --- | --- |
| [01：安装包与计数器](issues/01-installed-counter.md) | Linux 隔离环境从安装包通过签名、安装、授权、Wasm 计数和派生页发布。 | 不替代所有平台的冷安装及最终门禁。 |
| [02：启停和核心通知](issues/02-lifecycle-notices.md) | 旧格式及实验 YAML 页面均验收了六类通知、按授权投递和中断后的补办。旧格式验证了普通路径设置的授权与保留。 | 可重建缓存的卸载清理、可写 YAML 订阅与完整接口仍未验收。 |
| [03：两页字段写入](issues/03-metadata-batch.md) | 实验 YAML 用真实签名 Wasm 更新两页自有字段；只读页头时保留新增正文，缺少读证据或任一页写权时整批拒绝。中断可恢复并用原调用 ID 核对整批；停用插件后移页仍更新已标记引用。 | [接口冻结前的合同](issues/03-metadata-batch.md#接口冻结前需要补齐的合同)仍包括可写订阅、批量回执的前置中断分区和跨 Wiki 写入并发。 |
| [04：跨插件查询](issues/04-relation-query.md) | 已验证签名能力声明、静态发现、范围约束和显式选择。 | 没有完成实际转交、跨插件读取约束或关系增强汇总。 |
| [05：系统回收交接](issues/05-trash-handoff.md) | 已独立验证旧路径 Linux 适配器的真实交接与丢失回复查证。 | 插件交接入口、辅助进程、认领互斥和逐次回执仍需验收。 |
| [06：安装包与兼容](issues/06-release-gate.md) | [阶段评审](review-2026-12-17.md)用同一 Linux 安装包验证了当时的真实插件路径、普通 Markdown 和旧关系 Wiki。 | 尚未完成包括 WSL2、Dev Container 在内的最终门禁。未发布，未更换现用版。 |

最近安装包证据：[两页 Wasm 写入与查证，67 项组合验收](https://github.com/CLD1994/agent-plugins/commit/5a27a618ed93dcdf4588b4b59768670320d87ae9) · [字段通知与中断补办，84 项组合验收](https://github.com/CLD1994/agent-plugins/commit/4258ff57709d70fa290adf2d9ed78eead89edf03) · [普通 YAML 页面六类通知，65 项回归](https://github.com/CLD1994/agent-plugins/commit/6335baa708f03985b32d098cb0224bec2ac2f95d)。各批测试范围不同，含重复用例，不累计计数。

## 下一步

按[任务 03 的待确认合同](issues/03-metadata-batch.md#接口冻结前需要补齐的合同)补验证：写入意图已登记但核心日志未建立时中断；A 库提交期间 B 库发起插件调用及普通核心写入。结果记在开发分支。涉及可写订阅、可重试状态或正式契约的决定写入提案分支，再合入开发分支实施。跨插件查询按[独立前置验收](prerequisites.md#b-先证明查询不跨授权再接关系汇总)验证可见范围，不把发现结果当成执行结果。
