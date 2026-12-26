# 从安装包运行首个第三方计数器

> **给负责执行本任务的 Agent：** 逐项落实本任务。使用复选框跟踪各步骤。

**目标：** 交付可安装的 Draft 和可实际调用的独立计数器。

**架构：** 按[路线图](../map.md)实施；业务入口与内部实现保留各自边界。
**参考：** [提案](../../../plugins/draft/docs/proposals/plugin-host-interface/proposal.md) · [技术设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。本任务不得单独改动发布边界或现行规格。

---

Status: needs-triage
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/spec/runtime/interface.md
  - plugins/draft/docs/spec/runtime/admission-and-effects.md
  - plugins/draft/docs/spec/runtime/errors-and-observability.md
Parent: .scratch/draft-plugin-host/map.md


## 文件

- 修改 `plugins/draft/skills/draft/scripts/runtime/src/draft/cli.py`：为 `draft plugin` 接上管理、发现和调用，不把命令路由插到核心命令下。
- 新建 `plugins/draft/skills/draft/scripts/runtime/src/draft/plugin_host/contracts.py`、`registry.py`、`runner.py`、`cli.py`：分别放类型、登记、Wasm 执行和 CLI 接头。修改 `plugins/draft/skills/draft/scripts/runtime/pyproject.toml` 及 `plugins/draft/skills/draft/scripts/runtime/uv.lock` 锁定运行依赖。
- 新建 `plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_counter.py` 及 `plugins/draft/skills/draft/scripts/runtime/tests/fixtures/plugin_host/counter/`：独立参考插件源码、静态清单和可重复构建说明。参考源码不属于 Draft 运行包。

## 接口与调用约定

计划内的 Python 接口：`list_commands(wiki: Path) -> tuple[CommandInfo, ...]` 只读静态登记；`invoke(wiki: Path, request: InvocationRequest) -> InvocationOutcome` 负责命令和通知的同一条运行路径。请求包含插件身份、入口、类型化参数及关联标识；结果分别保留调用状态和单项操作结果。两者的数据类型由 `contracts.py` 唯一声明。公开 ABI（跨语言的参数与返回格式）在参考插件编写前用一个可编码的示例冻结；拒绝未知必需字段或接口版本。

## 步骤与验收

- [ ] 核对现有解析入口、安装封装和包体支持平台；用已登记的隔离 Wiki 作为最小样本。确定清单结构、显式安装来源和 Wasm 调用约定，给出一个真实可编译的计数器。清单读取不得执行 Wasm。
- [ ] 写先失败的用例：新环境装好包，命令发现不加载 Wasmtime；未启用或未授权拒绝；授权后显式刷新可读取两页并发布数字 2；保存后从确认通知走同一个计数器；权限不足、同名目标归属不明、或加入第三页后旧候选被拒绝。
- [ ] 实现从公开 CLI 到受限宿主读/发布的最小整条路径。没有匹配、查询帮助或回执时，不加载 Wasmtime；不开放 WASI 或任意路径。
- [ ] 运行 `uv run --project plugins/draft/skills/draft/scripts/runtime --locked pytest plugins/draft/skills/draft/scripts/runtime/tests/integration/test_plugin_counter.py -q`；在不含源代码目录的环境用实际安装包验证成功、拒绝和旧文件未覆盖，再提交。

## 清单检查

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

## 实施进度

静态清单的 CLI 入口已接通。已登记的隔离 Wiki 仍是本任务实际执行插件的验收样本。等命令绑定 Wiki 后，需要分别验证普通 Markdown 目录、候选根与正式根，不能因为找不到有效 marker 就把坏掉的受管根按普通目录处理。清单检查不涉及这项选择，也不冻结 Wasm 参数与返回接口。

首个增量已在 Linux 验证：7 项静态清单用例通过，核心非联网回归 2,454 项通过。实际 wheel 安装到新的虚拟环境，在源码目录之外成功检查清单；运行依赖来自已安装的本地副本，这不是冷环境依赖解析验收。云端从 PyPI 获取 Wasmtime 超时；未验证实际 Wasm 调用，任务不勾为完成。
