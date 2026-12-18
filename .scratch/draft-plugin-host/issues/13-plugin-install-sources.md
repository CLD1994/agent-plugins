# 支持本地、Git 和 npm 安装插件

**目标：** 从三个来源获取同一类签名 Wasm 包，并保留可查证、可重复的安装结果。

**参考：** [安装设计评审](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/package-sources-review.md) · [对抗评审](../../../plugins/draft/docs/proposals/plugin-host-interface/specs/adversarial-interface-review.md) · [接口评审](12-stable-interface-review.md)

Status: ready-for-human
Tracker-State: open
Design-Refs:
  - plugins/draft/docs/proposals/plugin-host-interface/specs/plugin-host.md
Parent: .scratch/draft-plugin-host/map.md

- [ ] 首先评审来源的语法、解析后的固定身份、公钥信任及失败回执；范围只包括获取预构建包，不包括运行 Git/npm 附带脚本或安装依赖。
- [ ] 在评审和实施计划确认后，先建立旧行为失败对照。用本地目录、隔离 Git 和测试 npm 来源交付相同签名内容，验身份与摘要一致；同包安装不启用、不授予权限。
- [ ] 三条入口均检验根资格、来源解析、签名、兼容性与提交前状态。分别验证换钥、解析来源变动、无效归档、并发换包和中断回执；旧包及既有授权在失败时不可被静默替换或扩大。
- [ ] 按任务 12 的最后一关进行同包验收；真实生产 Wiki、日用版、父分支和发行状态不因验收改变。
