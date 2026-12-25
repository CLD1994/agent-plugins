# Managed Check 接入运行时实现计划

> **给负责执行本计划的 Agent：** 逐项落实本计划。使用复选框跟踪各步骤。

**目标：**从一次已认证根选择到一次绑定读取，保持 Check 当前行为。

**架构：**内部兼容模块绑定根，转交原 checker，CLI 保留旧报告投影和异常处理。

**参考：**[提案](../../plugins/draft/docs/proposals/managed-check-runtime/proposal.md) · [目标规格](../../plugins/draft/docs/proposals/managed-check-runtime/specs/check-runtime.md)

## 全局约束

- 不迁移其他命令、过滤或分页；不改变维护索引、根选择、错误及输出。

### 任务 1：接通绑定读取

**文件：**运行时 `src/draft/_legacy_check_runtime.py`、`src/draft/cli.py` 和对应单元及 CLI 集成测试。

- [x] 定义内部 `LegacyCheckRead`，由 `RuntimeFactory.for_root(root: Path)` 返回仅支持 Check 的绑定对象。
- [x] CLI 沿旧选择与投影路径，委派绑定对象读取；原 checker 仍负责事实和索引维护。
- [x] 运行绑定测试、受管及普通 Wiki 检查，并对照旧版输出和文件变化。
