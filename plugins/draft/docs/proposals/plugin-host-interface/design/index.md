# 插件宿主设计

- [总体架构](architecture.md)：核心与宿主的分工、组件关系和调用路径。
- [安装](installation.md)：安装来源、可信包验证及登记事务。
- [Wiki 上下文](wiki-context.md)：Wiki 身份、本机状态、权限和命令快照。
- [运行环境](runtime.md)：Wasm 隔离、宿主调用限制与受控外部执行。
- [调度](dispatch.md)：扩展点、预演、变更通知、维护及插件间调用。
- [数据操作](data-operations.md)：页面协议、读取依据、字段更新、派生页发布。
- [中断恢复](recovery.md)：操作身份、持久证据、单项效果查证与恢复。
- [公开接口](interfaces/index.md)：清单、命令及 Wasm 调用接口。
