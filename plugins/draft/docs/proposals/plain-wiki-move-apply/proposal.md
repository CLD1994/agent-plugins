# 为普通 Wiki 提供可恢复的移页写回

在[只读预演](../plain-wiki-move-preview/proposal.md)之后，支持显式移动单篇 Markdown 并更新相关链接。进程若中途退出，可重新调用恢复入口把已受理的操作继续做完；遇到不符合记录的文件，不猜测、不覆盖。

首批只支持 Linux 本地文件系统、目的目录已存在的情形。要求能力探测通过，并要求用户在搬运期间关闭其他写入工具。已有预演入口保持只读。跨设备移动、掉电恢复、同时可见的多文件提交及外部编辑器并发不在本次范围。

[目标规格](specs/recoverable-move.md) · [设计](design.md) · [实现计划](implementation-plan.md) · [讨论](../../discussions/plain-wiki-move-recovery.md)
