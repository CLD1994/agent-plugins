# 为 managed Check 引入运行时入口

CLI 当前已经集中发现并认证受管根，却还直接调用 checker。先接通 Check 的根绑定读取接口，作为后续收敛 CLI 内部耦合的示范。这次不同时修改查询结果和分页行为。

[提案](../proposals/managed-check-runtime/proposal.md)
