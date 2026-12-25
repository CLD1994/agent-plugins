# 将受管 Check 接入根绑定运行时

## 为什么改

CLI 已负责发现并认证受管根，却仍直接调用检查器。命令层因而将根选择与检查事实耦合。让检查从绑定到指定根的运行时入口完成，有助于分清命令分派和检查职责。

## 这次改什么

只调整受管 `draft check` 的调用路径。保留检查器、既有报告投影和异常处理；不迁移普通 `wiki check` 或其他命令。

## 哪些规格需要新增或更新

补充[Check 运行时接入规格](specs/check-runtime.md)，涉及[运行时公共接口](../../spec/runtime/interface.md)；[Check 诊断契约](../../spec/draft/query-check-and-output.md#check-诊断合同)不变。

## 这次改动会影响什么

Agent 使用原命令、参数与结果，不需要调整。
