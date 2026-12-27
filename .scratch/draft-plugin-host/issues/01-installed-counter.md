# 从安装包运行首个第三方计数器

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 交付可安装的 Draft 和可实际调用的独立计数器。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design/index.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: ready-for-human
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/delivery.md
  - plugins/draft/docs/spec/operations/requests.md
  - plugins/draft/docs/spec/operations/execution.md
  - plugins/draft/docs/spec/operations/results.md
Parent: .scratch/draft-plugin-host/map.md


## 文件

- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/cli.py`：为 `draft plugin` 接上管理、发现和调用，不把命令路由插到核心命令下。
- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/` 下的 `contracts.py`、`registry.py`、`package.py`、`paths.py`、`host.py`、`runner.py`、`service.py`、`cli.py`：分别承载类型、登记、签名包、路径范围、宿主操作、Wasm 执行、调度和 CLI 接头。修改运行时 `pyproject.toml` 及 `uv.lock` 锁定运行依赖。
- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/confirmed_changes.py`，在核心 `operations.py` 确认完成后收集通用变更，由 CLI 在写锁释放后交给宿主。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_counter.py` 及 `plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/counter/`：独立参考插件源码、静态清单和可重复构建说明。参考源码不属于 Draft 运行包。

## 接口与调用约定

Python 接口：`registry.list_commands(wiki: Path) -> tuple[CommandInfo, ...]` 只读静态登记；`service.invoke(wiki: Path, request: InvocationRequest) -> InvocationOutcome` 负责命令和通知的同一条运行路径。请求包含插件身份、入口、类型化参数及关联标识；结果分别保留调用状态和单项操作结果。两者的数据类型由 `contracts.py` 唯一声明。实验 ABI（跨语言的参数与返回格式）与参考插件一并实现、验证和评审；安装拒绝未知运行时字段、能力或接口版本。稳定公开接口与支持根范围在发布前确认。

## 步骤与验收

- [x] 核对现有解析入口、安装封装和包体支持平台；用已登记的隔离 Wiki 作为最小样本。确定实验清单结构、显式安装来源和 Wasm 调用约定，给出一个真实可编译的计数器。清单读取不得执行 Wasm。当前实际平台验证限于下述 Linux 环境。
- [x] 写先失败的用例：新环境装好包，命令发现不加载 Wasmtime；未启用或未授权拒绝；授权后显式刷新可读取两页并发布数字 2；保存后从确认通知走同一个计数器；权限不足、同名目标归属不明、或加入第三页后旧候选被拒绝。
- [x] 实现从 CLI 到受限宿主读/发布的最小整条路径。没有匹配、查询帮助或回执时，不加载 Wasmtime；不开放 WASI 或任意路径。
- [x] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_counter.py -q`；在不含源代码目录的环境用实际安装包验证成功、拒绝和旧文件未覆盖，再提交。

## 清单检查

下文保留既有实验候选的清单验证证据。正式清单采用[当前接口设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design/interfaces/manifest.md)，不以旧格式的字段和命令绑定限制正式插件。

`draft plugin inspect MANIFEST --json` 读取 Agent 明确指定的 UTF-8 JSON 文件。它在任何目录中都能运行，不定位 Wiki、不登记插件、不授予权限，也不加载 Wasm。它用于在安装之前查看清单声明的命令，不能证明发布者身份、插件已安装或命令具有其中声称的效果。安装登记和实际调用分别验证这些条件。

清单用 `interface` 声明接口版本，格式为「主版本.次版本」；`name` 是插件自报的短名，`version` 是发行版标签。每一项 `commands` 提供唯一的命令名、说明、参数及效果说明。参数说明包括名称、类型和是否必填。同一对象内出现重复字段、同一清单内出现重复命令，或接口主版本不支持时，Draft 返回结构化错误。此入口只读声明；已安装插件的命令发现和授权核验仍在本任务验收范围内。

```json
{
  "interface": "1.0",
  "name": "topic-counter",
  "version": "0.1.0",
  "commands": [
    {
      "name": "refresh",
      "summary": "统计主题页面",
      "arguments": [{"name": "topic", "type": "string", "required": true}],
      "effects": ["发布统计结果"]
    }
  ]
}
```

## 可评审的实验接口

本次实现用 `--experimental` 显式选择插件管理与执行入口，只在已登记隔离根验证；普通 Markdown 与候选根的产品范围仍待决定。以下编码用于本分支验证，不作为稳定 ABI 发布。

- 安装来源是显式本地目录，含 `manifest.json`、`module.wasm` 和 `signature.ed25519`。调用者通过 `--publisher-key` 提供已信任的原始 Ed25519 公钥；签名覆盖原始清单与模块字节。完整身份由公钥指纹和清单短名构成，显示名不承担身份认证。复用成熟的 `cryptography` 验签，不自行实现密码算法。升级留待生命周期任务。
- `install`、`enable`、`grant` 分别登记、启用和授权；`commands` 只读登记。`invoke ID COMMAND --arguments JSON --invocation-id ID` 通过同一运行路径处理显式命令和通知。机器本地 SQLite 记录包、启用、权限及回执，不放入 Wiki；Wiki 绑定规范路径和目录身份。
- 实验 ABI 使用 `draft_experimental_1` 的参数读取、查询页面、读取页面及发布函数。查询句柄只在当次调用有效。插件导出 `memory` 与 `run() -> i32`，没有 WASI。WAT 参考源码独立构建，运行包不携带它。
- 当前预算为 10,000,000 fuel、16 MiB 内存、5 秒 Wasm 执行、4 MiB 模块和每次读写 1 MiB；宿主在每次调用重验权限，执行前与发布前检查期限。Wasm 中断不承诺打断本机文件系统调用。
- 发布采用现有受管操作日志与写锁，加入 `plugin.publish` 操作类型。查询成员及已读内容作为输入证据，锁内重验后才写入；归属和单项结果单独记录。日志未能确认完成时报告未确认，不凭文件存在判定成功。
- 核心只发布已确认的通用变更，锁释放后交给宿主，无匹配时不加载引擎。六类通知的扩展由[任务 02](02-lifecycle-notices.md)维护；维护补办和普通 Markdown 接线继续按任务边界验收。

## Comments

2026-12-17，Cloud Codex 从指定远端分支核对基线 `f3d2633199988960185fbe8f5ed6fa3a5e4ce2a6`，按直接实施授权继续本任务。Linux x86_64、glibc 2.41、Python 3.12.14 已从官方 PyPI 完成索引访问、下载和独立虚拟环境安装，取得 `wasmtime 51.0.0` 的 `manylinux1_x86_64` wheel。无导入的普通 Wasm 实际返回 `add(20,22)=42`，fuel 从 10,000 降为 9,996；空 Linker 拒绝 WASI 导入。其他平台和 Python 版本仍需分别执行验证。

实际 wheel 经冷 uv 缓存安装，在源码树之外通过 `draft` 命令完成安装、发现、未授权拒绝、授权后发布 2、新增页面后自动发布 3，以及同名用户页面保持原文。参考插件只导入实验 Wasm ABI，不导入 Draft 私有模块。依赖下界和锁定包分别验收；Wasmtime 51.0.0 与 cryptography 46.0.7 已实际运行。

集成用例还覆盖查询期间加入新成员、范围外正文变化、运行期间撤权、停用/重装、重复调用、WASI 导入拒绝、fuel 耗尽、越界内存、符号链接和路径逃逸拒绝。核心写入未确认时不通知；核心已保存而插件失败时保留核心成功；插件写入发生但回执丢失时，查询回执和相同请求均不重复写入。

核心单元测试 1,036 项及 2 个子用例通过，核心非联网集成测试 1,434 项通过；补充长页面样本后，计数器和冷安装入口另行复测。核心联网测试 9 项均通过，涵盖依赖上下界、构建和安装。适配层单元测试 151 项、非联网集成测试 334 项、联网集成测试 1 项通过，适配层格式、Ruff、Pyright 门禁通过。Cloud 的默认 uv 缓存不可写，测试使用任务专用缓存；要求祖先无 Git 仓库的分发测试在专用隔离目录执行。

新增宿主及测试的 Ruff 和格式检查通过。完整核心静态门禁保留基线已有的 4 项 Ruff 诊断、9 个文件格式差异和 7 项 Pyright 诊断；在起点提交的独立副本使用相同工具复现，未新增诊断。该基线状况仍需由相应维护任务处理，不能把本次回归通过等同于完整发布门禁通过。

普通 Markdown 目录、候选根和其他平台/Python 版本的产品范围与实测仍待补齐。有效 marker 缺失或损坏不能作为降级为普通目录的依据。本步不冻结公开 CLI / ABI；升级、跨机器归属和插件回执对接恢复由后续任务继续验收。首次创建派生页复用现有受管页面与父导航验证；查询范围外正文变化不阻断计数发布的用例已覆盖。任务保持开放，供实验接口与代码一并评审。
