# 支持本地、Git 和 npm 安装插件

**目标：** 从三个来源获取同一类签名 Wasm 包，并保留可查证、可重复的安装结果。

**参考：** [安装行为](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/installation.md#插件包身份与安装) · [获取与登记设计](../../../plugins/draft/docs/proposals/plugin-host-interface/design/installation.md#获取包快照与信任边界) · [接口评审](12-stable-interface-review.md)

Status: ready-for-agent
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugins/installation.md
Parent: .scratch/draft-plugin-host/map.md

- [ ] 安装一律获取已构建并签名的包，下载源不能授予权限或改变发布者信任；首次安装后保持停用，失败不应替换旧安装或扩大授权。Git 和 npm 不执行项目脚本、构建和依赖安装。按以下命令与验收实现来源适配，不增加包内执行。
- [ ] 在评审和实施计划确认后，先建立旧行为失败对照。用本地目录、隔离 Git 和测试 npm 来源交付相同签名内容，验身份与摘要一致；同包安装不启用、不授予权限。
- [ ] 三条入口均检验根资格、来源解析、签名、兼容性与提交前状态。分别验证换钥、解析来源变动、无效归档、并发换包和中断回执；旧包及既有授权在失败时不可被静默替换或扩大。
- [ ] 按任务 12 的最后一关进行同包验收；真实生产 Wiki、日用版、父分支和发行状态不因验收改变。
- [ ] 用没有 Node.js 和 npm 的环境验 npm 来源；用只含源码的 Git 提交验提示缺少预构建包。另验标签解析到 A 后中断、标签移到 B：重试原请求只能取 A 或报告 A 不可取得；登记已发生但回执丢失时先只读查证。

## 来源适配与安装回执

**文件：** `src/draft/plugin_host/install_sources.py` 固定 Git 与 npm 输入；`package.py` 读取受限的签名材料；`registry.py` 在同一事务写安装及回执；`cli.py` 暴露安装与查证命令；`tests/integration/test_plugin_install_sources.py` 运行真 CLI。

- [ ] 对照旧安装包，新来源和安装查证均未注册。为安装添加互斥来源，远端要求 `--install-id`；`install-receipt` 使用相同 Wiki 与 ID，只返回已确认、未确认或未记录。两次不同输入不能复用 ID。
- [ ] Git 使用临时裸库及固定提交对象读三份普通文件，不检出、不构建。npm 读取精确版本元数据，用 SHA-512 验证同源归档；只解析归档内容，不运行包、不需要 Node.js。两路返回与本地安装相同的清单、Wasm、签名和独立公钥读入模型。
- [ ] 给同一签名包分别建立本地目录、临时 Git 仓库和测试 registry。核对来源标识、共同的包身份和摘要、均初装停用。随后测试固定标签后请求中断、标签改指、无交付包的提交、归档不符、包换签名者、升级摘要变化及重复安装 ID。
- [ ] 以真实的 `install-receipt` 查证已经提交的安装程序结果，不重新抓取或重跑安装；无确认回执时不猜测。旧本地安装形式仍可用。开发分支保留验证范围和 Linux/WSL2/Dev Container 候选包证据。

## 既有候选的对照输入

复跑既有来源测试时，使用 Git HTTPS 或本机仓库、精确 npm 版本及 HTTPS registry（隔离测试可使用环回 HTTP）。旧候选拒绝 URL 内凭据、查询参数及重定向；获取预算为 30 秒，Git 暂存监测上限 64 MiB，npm 另有下载及解包上限。以上是候选测试条件，最终预算与输入限制须按接口评审收口。用普通超限文件、无 Node.js/npm 环境、只含源码的提交、移动标签及独立签名公钥对照；失败后核对已安装内容、授权与原请求回执。
