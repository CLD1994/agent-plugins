# 实现计划：普通 Wiki 单篇写入

**目标：** 在独立样本上完成创建、读回、带摘要更新及再次读回，并验证冲突不造成覆盖。

**参考：** [提案](../../plugins/draft/docs/proposals/plain-wiki-write/proposal.md) · [规格](../../plugins/draft/docs/proposals/plain-wiki-write/specs/plain-wiki-write.md) · [设计](../../plugins/draft/docs/proposals/plain-wiki-write/design.md)

- [x] 实现创建和带旧摘要的更新，复用移页写入锁；测试同名、摘要过期、移页待恢复、不可核路径和 CRLF 保持。
- [x] 接入显式根目录及内容文件的 CLI，提供稳定 JSON 结果。通过公开命令核对路径、字节、摘要和错误。
- [ ] 联合只读入口、链接检查和已验收的移页恢复，先完成一次可靠的临时 Wiki 工作流；真实 Wiki 不作为测试夹具。

Linux 临时 Wiki 已通过公开 CLI 的创建、回读、更新、搜索、预演、移页与查链连跑。重复创建和过期摘要更新均被拒绝；另用既有子进程用例核验移动中断恢复。固定版重建、真实 Wiki 试运行及 Git 回读单独验收。
