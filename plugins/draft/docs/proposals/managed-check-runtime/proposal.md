# 将 managed Check 接入根绑定运行时

CLI 从现有根选择器接收已经认证的根，把根交给内部 factory，再通过绑定读取入口取得既有 Check 报告。检查事实仍由 checker 取得，不由 CLI 推导。

仅处理受管 `draft check`。不迁移普通 `wiki check`、其他命令或现有分页与结果投影，也不宣称完整的公共运行时接口已实现。

[目标规格](specs/check-runtime.md) · [实现计划](implementation-plan.md)
