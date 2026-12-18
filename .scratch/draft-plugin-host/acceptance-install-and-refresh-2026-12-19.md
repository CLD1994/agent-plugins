# 显式刷新、旧操作查证和三种安装来源的验收

[实施计划](map.md) · [刷新任务](issues/09-current-summary.md) · [安装任务](issues/13-plugin-install-sources.md) · [受验源码](https://github.com/CLD1994/agent-plugins/commit/0d38451f4824d323424614f0ad4f52eb6d3cbfa6)

## 候选包和范围

2026 年 12 月 19 日。非可编辑安装的 `draft_runtime-0.3.0-py3-none-any.whl`，SHA-256 为 `eef3bbcbd6559574a3207ba9344055838bdec1a0473a05df4dedacfe12e548b2`。同一摘要在云端 Linux、WSL2 Ubuntu 26.04（Python 3.14.4）和 Dev Container（Python 3.12.16）验证。实验入口仍需 `--experimental`；本记录不冻结 ABI、发布、不修改现用版本或迁移生产 Wiki。

| 条件 | 实际验收 |
| --- | --- |
| Agent 直接读取 Markdown、显式刷新汇总 | 已保存文件用系统读命令直接读取。显式 `invoke` 返回调用与发布效果，Agent 以目标路径和操作 ID 核对；来源变化或不可核实时不发布旧结果。关系提供方恢复后重新查证。 |
| 既有回收触发 | 读同一 Wiki 的文件不会消费到期项；原有合格查询仍推进，`check` 与预演不推进。 |
| 旧实验版的未确认操作 | 用基线 wheel `ef6c3292…` 生成记录，中断发生在文件发布或系统回收适配器接收之后。候选包可只读查证原记录并恢复原操作，无重复写入、无重复交接；初始发布仍需原授权才能主动恢复未确认记录。未扫描生产状态。 |
| 三种安装来源 | 同一签名包由目录、隔离 Git 仓库和环回 npm registry 提供，身份和摘要一致，不启用、不增权、不加载 Wasm。npm 用无外部工具的 PATH 验证。 |
| 来源固定、拒绝与重试 | Git 标签解析后中断再移动标签，原请求仍取原提交；新请求遇到只有源码的提交时缺包即拒绝。npm 归档不符、独立公钥不符、升级预期摘要不符及安装 ID 改换来源均有反向。提交后失去响应可只读查证；重复原 ID 不再访问来源。 |

## 命令与结果

- Linux 核心非联网集成：按同一次收集的清单分段覆盖 1706 项，另过发行门禁 3 项。首次运行中有一项因测试环境的 PATH 不含 Ruff 而未能启动工具，补齐环境后该项单独复验通过；没有修改源码绕过断言。
- Linux 专项：5 项三源安装、2 项汇总真实入口、9 项 CLI 回收/预演关联对照；管理和维护合跑初始新增 3 项安装用例为 31 项通过。核心单元 1160 项及 2 个子测试通过，Ruff 与 Pyright 通过。另验旧安装包三项对照按预期失败：不存在新安装选项，两项汇总仍暴露混合入口。
- WSL2：`test_plugin_install_sources.py` 与 `test_plugin_relation_summary.py` 合计 7 项通过；`test_cli.py` 的回收对照 4 项通过。
- Dev Container：与 WSL2 使用相同 wheel、相同测试和范围，均通过。
- 实验版回执跨包实测在 Linux 完成；未将真实生产 Wiki 安装或回收目录用作测试。未调用公网 npm registry、未验证带认证的远端来源，未验证原生 Windows。Git 与 npm 采用隔离来源，npm 的 HTTP 测试实际经过 CLI 下载与完整性校验。
