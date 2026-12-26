# 统一 YAML Wiki 的受限读取与设置

> **给负责执行本计划的 Agent：** 使用复选框跟踪验收。

**目标：** 在运行字段与派生工作流的同一个 YAML Wiki 内提供页面发现、读页面、读可见链接和读获准普通设置。

**架构：** 在 `plugin_host/runner.py` 和 `host.py` 分离公共读取能力与页头专属写能力，统一复用 Wiki 权限、协议解析和来源观察。`registry.py` 以已声明并实际支持的能力核定组合，而非按“旧格式插件”屏蔽公共接口。Wasm 只能经授权的客体接口读取，不把本机设置混入 Wiki 内容。

**参考：** [首版接口](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugin-host.md#首版插件可调用的接口) · [实施计划](../map.md)

## 全局约束

沿用[路线图](../map.md#全局约束)。同一作用范围检查页面、链接以及输出目标；仅核验白名单页面链接，不读取范围外页面内容。

---

- [ ] 用旧包证明同一设置签名插件在 YAML 安装或入口被拒绝；新包中同一 YAML Wiki 可分别通过受限查找、页面和链接读取、普通设置。保持过滤、观察证据和页头写入只限自有命名空间。
- [ ] 验授权缺失、公开页指向不可见私有页、设置被替换及查询成员变化。前两种不返回越权数据，后两种阻止发布过期派生页。复制 Wiki 仅保留普通设置，不复制本机授权。
- [ ] 新建 `tests/integration/test_plugin_yaml_read_surface.py`；运行该用例及 `test_plugin_settings.py`。保存相同签名包和原 wheel 对照。
