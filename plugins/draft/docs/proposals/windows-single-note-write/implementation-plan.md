# Windows 单篇写入实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划，使用复选框跟踪。

**目标：** Windows 上原生运行三条普通 Wiki 单篇写入命令，失败不会用新内容覆盖原稿。

**架构：** CLI 保持参数和响应，写入入口在 Windows 选择单篇存储后端。原生后端自己负责目录验证、锁、恢复门禁和发布，不能调用仅 Linux 的目录打开逻辑。

**参考：** [提案](proposal.md) · [设计](design.md) · [规格](specs/windows-single-note-write.md)

## 全局约束

只用隔离 NTFS 样本验证；不写真实用户资料；不引入第三方运行依赖；Linux 与 Windows 移页命令不扩展。

### 任务 1：接通三条单篇写入命令

- [x] 在 `wiki_write.py` 做平台分派；Windows 后端 `wiki_write_windows.py` 提供 `write_windows_page(root, page, data, expected_sha256, *, append) -> str`。
- [x] 在 `tests/integration/test_wiki_write_windows.py` 用真实 CLI 观察创建、替换、追加、重复请求、占用路径、未完成移页和并发拒绝。核对退出状态及文件字节、名称、摘要。
- [x] 对目标无法安全替换的场景，验证目标原字节与相邻笔记不变。

### 任务 2：验证并交付候选

- [x] 用固定 Python 3.12 和锁文件构建、安装非可编辑候选，从 Windows `draft.exe` 运行隔离样本；确认只读仍可用，移页仍拒绝。
- [x] 在 Linux 分开运行核心单元与非联网集成回归，运行静态检查；验证 Windows 后端不影响 Linux 入口。
- [x] 从干净开发分支交付；核对远端提交、测试范围和未承诺的边界。

### 验收结果

- [受测版本 `edd5798`](https://github.com/CLD1994/agent-plugins/commit/edd579893d481138c86bccc0129c49ac93ffd0fb)：Windows AMD64、Python 3.12.16，从锁定依赖非可编辑安装，11 项原生 CLI 集成测试通过；Windows 后端和测试定向 Pyright 零错误。实装 `draft.exe` 已完成创建、更新、追加、回读，移页仍拒绝。
- Linux：相同代码内容，核心单元 1036 项及 2 个子测试通过，核心非联网集成 1381 项通过（11 项 Windows 跳过、8 项联网排除）；改动文件静态检查通过。全量 Pyright 的 5 条诊断与原基线相同，本次未修。
- 仅在隔离样本与候选分支验收。未合并主线、未更新正式安装、未变更现行规格。
