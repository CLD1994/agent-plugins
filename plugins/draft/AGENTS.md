# AGENTS.md

本文件适用于 `plugins/draft/` 子树。执行本子树任务前，先读取仓库根目录
`AGENTS.md`，再读取本文件。

## 规格入口

现行设计规格从根目录 `CONTEXT-MAP.md`、本插件 `CONTEXT.md` 和
[设计规格入口](docs/spec/index.md) 定位；`docs/adr/` 解释架构取舍。

## 测试布局

- 核心测试位于 `skills/draft/scripts/runtime/tests/`，插件适配层测试位于
  `scripts/tests/`；两侧都只使用 `unit/` 和 `integration/` 两个顶层分类。
- `network` 是集成测试的执行属性，不是第三类测试。它只标记依赖外部索引、
  依赖解析或下载、冷 uv 缓存的测试。
- 除解释器导入被测源码外，单元测试不得访问真实文件系统、启动子进程或修改
  进程级环境；涉及这些边界的用例必须放入 `integration/`。
- 核心和适配层测试必须分开运行，不得在一条 pytest 命令中同时收集两个测试树。

## 测试替身

- 本子树采用偏模拟派策略。测试替身必须受真实接口约束，并放在具有独立语义的
  协作者边界；不要把私有调用图复制为交互断言。
- 适配层单元测试可以替换适配层拥有的验证、持久化、输出和非确定性协作者；真实
  所有权、权限、符号链接、锁、原子写和清理失败必须保留集成测试。
- 适配层生产代码只依赖标准库且不得导入核心 `draft` 包；核心不得导入插件适配层。

## 测试命令

```bash
RUNTIME=plugins/draft/skills/draft/scripts/runtime

uv run --project "$RUNTIME" --locked pytest "$RUNTIME/tests/unit" -q
uv run --project "$RUNTIME" --locked pytest plugins/draft/scripts/tests/unit -q

uv run --project "$RUNTIME" --locked \
  pytest "$RUNTIME/tests/integration" -q -m 'not network'
uv run --project "$RUNTIME" --locked \
  pytest plugins/draft/scripts/tests/integration -q -m 'not network'

uv run --project "$RUNTIME" --locked \
  pytest "$RUNTIME/tests/integration" -q -m network
uv run --project "$RUNTIME" --locked \
  pytest plugins/draft/scripts/tests/integration -q -m network
```

适配层格式/静态/类型检查的唯一权威入口（cwd 无关，git 解析仓库根并内部 cd 到
适配层目录；仓库外、runtime 缺失、无 Python 文件或工具失败时非零退出）：

```bash
bash plugins/draft/scripts/check-adapters.sh
```

核心 ruff/pyright 在运行时项目目录中执行，以读取该项目的配置：

```bash
REPO_ROOT="$(git rev-parse --show-toplevel)"
RUNTIME="$REPO_ROOT/plugins/draft/skills/draft/scripts/runtime"

(
  cd "$RUNTIME" || exit
  uv run --locked ruff check . &&
    uv run --locked ruff format --check . &&
    uv run --locked pyright
)
```


## 优质的可参考项目

- [git](https://github.com/git/git) : 类似功能需要参考实现时，先在本机查找 Git 源码树。找不到源码时，不要自行克隆而是向用户申请提供源码。不得以未经核验的记忆替代源码结论。


## 插件宿主实验验收

`draft plugin` 的管理和执行子命令通过 `--experimental` 选择实验接口，目前只在已登记的隔离 Wiki 验收；普通 Markdown 和候选根的
公开支持范围由插件宿主计划继续维护。测试必须把 `XDG_STATE_HOME` 指向独立目录，
隔离机器本地安装、授权和回执。参考插件位于运行时测试树的
`tests/fixtures/plugin_host/counter/`，不随运行包交付。

核心写入只发布通用的已确认变更，不导入或辨认具体插件。新增通知接线时，应验证
锁已释放、无变化或未确认写入不通知，以及插件失败不改写核心写入的结果。
移动、回收和恢复通知使用同一事务的已核验字节与领域移动事实。恢复的页面落盘
不代表关联清理完成；应通过 `test_plugin_notices.py` 的真实 CLI / Wasm 场景验证。

维护补办使用本机待办代次，不重放旧通知。改动调度或回执时，运行
`test_plugin_maintenance.py`，核对同 Wiki 并发、不同 Wiki 隔离、权限变化、超时前后
的单项效果，以及只读查证不消费待办。设置、派生页和恢复凭据不能作为卸载缓存清理。

普通内容设置通过实验清单声明与 `grant --settings` 明确绑定，宿主只读 Wiki 内的
该插件设置，不接管配置目录。修改设置接线时，运行 `test_plugin_settings.py`，核对
复制后重新安装与授权、设置来源变化、当前权限，以及卸载保留设置和恢复证据。
当前实验只验收 Wiki 相对路径设置；通用缓存登记与清理仍由任务 02 维护边界。

能力声明、授权和选择的静态验收在 `test_plugin_capabilities.py`，样本位于
`tests/fixtures/plugin_host/capabilities/`。发现和静态帮助不加载 Wasmtime，也不消费维护待办；
只有当前启用、授权和主版本均匹配的提供方可以出现在结果中。该组测试不证明通用依赖、能力调用、多级调用或循环拒绝已交付；这些由任务 15 维护验收，参考关系查询与汇总由任务 04 验收。

`test_plugin_metadata_boundary.py` 用旧关系 CLI 和真实 Wasm 验证现有多页确认、进程中断
恢复及移页兼容。它不代表插件字段批量更新或新页头格式已接入；任务 03 单独维护这些验收。

`test_plugin_handoff_adapter.py` 只验证现有 Linux Freedesktop 回收适配器。测试在子进程
导入 Send2Trash 前设置独立 `XDG_DATA_HOME`，并先核对后端和设备，避免写入日常回收站。
不满足隔离条件的环境跳过；这项验证不代表插件交接入口或其他系统回收后端已交付。

`handoff-receipt` 只投影旧内置路径的条目级证据，不是插件执行入口或逐次尝试回执。
修改查证时运行 `test_plugin_handoff_receipts.py`，核对操作前保存的查找依据、适配器前后
中断、日志可见但尚未确认、回复丢失及重复只读查询。它不得启动 Wasm、子进程、维护、
恢复或重试。真实系统回收的隔离准备与独立读回共用 `tests/integration/handoff_support.py`。

安装包兼容验收同时运行 `test_plugin_distribution.py` 和 `test_plugin_host_release.py`，
通过集成测试的 `candidate_runtime` 夹具共享一次构建、一次冷安装的 wheel。前者验收
已有实验功能，后者比较普通 Wiki、六类通知和旧版关系；这些阶段结果不代表完整发布批准。
版本、导入位置与制品摘要由夹具输出，执行子进程的 cwd 和本机状态均须在隔离目录。
