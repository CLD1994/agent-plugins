# Windows 单篇写入设计

[行为契约](specs/windows-single-note-write.md)要求拒绝不可信路径和过期内容。Windows 单用一个文件系统后端；它打开并固定目录祖先、拒绝重解析点，并沿用根下的 Draft 写入协调名称。若存在未完成的移页凭据，不自行清除。Windows 只支持本机固定 NTFS 和遵守相同锁语义的 Draft 进程，不宣称可混用 WSL 锁。

内容先在同一目录独占暂存。创建使用不替换目标的发布动作；更新、追加在持锁时核对原文件字节和身份，重新观察后再发布。不能安全保留现有文件访问权限时拒绝，不用临时文件继承的权限覆盖原文件的特定设置。Linux 的目录句柄和移页恢复实现不变。

参考：[目录句柄的打开与共享方式](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew) · [同卷改名和替换的选项](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw)。
