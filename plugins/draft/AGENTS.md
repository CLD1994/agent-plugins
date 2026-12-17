# AGENTS.md

本文件适用于 `plugins/draft/` 子树。执行本子树任务前，先读取仓库根目录
`AGENTS.md`，再读取本文件。

## 规格入口

现行设计规格从根目录 `CONTEXT-MAP.md`、本插件 `CONTEXT.md` 和
[设计规格入口](docs/specs/index.md) 定位；`docs/adr/` 解释架构取舍。

## 变更文档

启动新功能或改动行为前，先读取 [Sword brainstorming](../sword/skills/brainstorming/SKILL.md)。讨论放在 `docs/discussions/`。

接手一项改动时，先读 `docs/proposals/<变更>/proposal.md`，看为什么改、改什么，再沿链接读目标规格和相关设计。想知道当前承诺什么，改读 [现行规格入口](docs/specs/index.md)，不把提案、计划或 ADR 当作现行行为。

追查来源时沿反向链接读当时的讨论或固定 Git 版本，不改写历史定位符。已有 `.scratch/` 任务继续做执行跟踪，不复制提案正文。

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

