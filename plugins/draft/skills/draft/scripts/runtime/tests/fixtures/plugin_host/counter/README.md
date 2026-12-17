# 隔离验收用计数器

这是独立的 WAT 参考插件。它只导入实验宿主 ABI，逐项读取查询结果，自己计算页数，再请求发布完整 Markdown。它不导入 Draft 的 Python 模块。`build.py` 把 WAT 编译为普通 Wasm，并用固定测试密钥签名；该密钥只供测试，不用于识别真实发布者。

在运行时项目目录执行：

```bash
uv run --locked python tests/fixtures/plugin_host/counter/build.py /绝对路径/counter-package
uv run --locked draft plugin install /绝对路径/counter-package \
  --publisher-key /绝对路径/counter-package/publisher.pub \
  --root /绝对路径/隔离Wiki --experimental --json
uv run --locked draft plugin commands --root /绝对路径/隔离Wiki --experimental --json
```

安装输出的 `plugin_id` 是完整身份。先分别执行 `plugin enable ID` 和
`plugin grant ID --read pages --publish pages/count.md`，两条命令都带相同
`--root` 和 `--experimental`。安装与启用都不会自动授予权限。

```bash
uv run --locked draft plugin invoke ID refresh \
  --arguments '{"topic":"pages","target":"pages/count.md"}' \
  --invocation-id 00000000000000000000000000000001 \
  --root /绝对路径/隔离Wiki --experimental --json
```

每次新调用使用新的 32 位小写十六进制标识；有效授权下，相同标识与相同请求只返回已记录结果。
`plugin receipt INVOCATION_ID` 只读查证，不运行插件。`disable` 保留权限，
`revoke` 清空权限，`uninstall` 删除该 Wiki 的安装与权限，保留派生页和回执。

样本先用 `draft init` 创建已登记根，再用 `draft create` 创建 A、B 两页。
计数器的默认通知参数是读取 `pages`，发布 `pages/count.md`。
查询明确排除这个目标页；新派生页和父导航使用同一个受管写入计划提交。
结果正文末行是 `2`；再创建 C 后末行应为 `3`。目标已被用户占用时返回
`plugin.target_unowned`，不覆盖该页面。

## 实验 ABI

清单 `interface` 继续使用 `1.x` 的静态声明协议；可执行部分另外声明
`runtime.abi = "draft_experimental_1"`。此 ABI 和管理参数尚待整体评审，
只有显式实验入口安装的插件才会运行。当前验收只覆盖 Linux 上的已登记隔离根。

包由 `manifest.json`、`module.wasm`、`signature.ed25519` 组成。Ed25519 签名覆盖
`b"draft-plugin-v1\0" + manifest_bytes + b"\0" + wasm_bytes`。安装者显式提供
32 字节原始公钥；身份是 `ed25519:SHA256(public_key)/manifest.name`。
公钥代表安装者所信任的签名方，不声称验证了现实中的姓名或组织。安装包的
内容摘要与签名一起保存在本机登记内；运行前重新验证。升级另行验收。
真实发布者的公钥应从独立可信渠道核对；此目录内自带的公钥仅用于隔离测试。

模块导出 `memory` 和 `run() -> i32`，返回 0 代表插件执行结束。各导入属于
`draft_experimental_1`，所有参数与返回值均为 i32。字符串用 UTF-8 字节编码，
指针和长度必须位于模块内存内，输出缓冲区不足时本次调用失败。

| 导入 | 参数及结果 |
| --- | --- |
| `argument` | `(name_ptr, name_len, out_ptr, capacity)`；取得声明的字符串参数，返回字节数。 |
| `context` | `(out_ptr, capacity)`；返回含 `command`、`invocation_id` 和定位通知 `notices` 的 JSON 字节数。 |
| `pages` | `(prefix_ptr, prefix_len, exclude_ptr, exclude_len)`；查找授权目录内的 Markdown，排除明确指定的单个输出路径，返回当次调用的查询句柄。 |
| `page_count` | `(handle)`；返回该查询的成员数。 |
| `page_read` | `(handle, index, out_ptr, capacity)`；读取该查询成员的完整 UTF-8 内容，返回字节数。 |
| `publish` | `(target_ptr, target_len, content_ptr, content_len)`；请求发布完整 Markdown，返回单项效果的序号。 |

宿主逐次核对权限，保存查询成员、目录成员及已读内容的证据，发布时在核心写锁内
重验。目标已存在时要求本机归属记录匹配；发布新页面时沿用受管叶页面和父导航规则。
查询发生目录成员变化时拒绝旧候选；查询范围外页面的正文变化不使它失效。

模块正常返回不表示发布已成功。调用结果分别列出运行 `status` 与 `effects`；
只有单项 `published` 表示该写入和回执都完成。未确认结果不会因重复调用而重做。
中断恢复沿用核心日志；插件回执的恢复接线和跨机器派生归属仍需后续验收。
没有匹配通知、检查清单、查命令和查回执都不加载 Wasmtime。

自动通知覆盖受管根的页面新增、更新、移动、回收、恢复和链接变更。实验名称为
`page.created`、`page.updated`、`page.moved`、`page.trashed`、`page.restored` 和
`links.changed`。同次写入的类型与路径去重，按订阅和读权限合并，同一插件只调用一次。
移动的旧位置和新位置各提供一条定位通知；只有获准路径会进入插件上下文。
这仍是实验编码，不冻结正式移动协议或普通 Markdown、候选根的支持范围。

通知依据来自执行器已经校验的写前和写后字节，链接使用同一 Markdown 解析器比较。
回收在耐久保留态确认，恢复在关联记录清理完成、写锁释放后确认。文件已经可见但
日志或清理未完成时不通知；Wasm 取得上下文前还会重新核对权限。派生输出不会递归
触发自身。已有恢复冲突规则继续生效：若插件首次发布新页改变了父导航，不能据插件
成功绕过恢复核验。计数器往返样本先生成目标页，之后的通知只更新该页。

`notices.wat` 是同一实验 ABI 的独立记录器，将收到的上下文写成派生页，供六类通知
测试回读核对。可通过 `build.py OUTPUT --wat FILE --manifest FILE` 构建不同清单的样本。
它不读取 Draft 内部模块。查询维护补办、普通设置同步及其他平台验收仍在计划内。

## 可重复验证

```bash
uv run --locked pytest tests/integration/test_plugin_counter.py -q
uv run --locked pytest tests/integration/test_plugin_manifest.py -q
uv run --locked pytest tests/integration/test_plugin_notices.py tests/integration/test_plugin_lifecycle.py -q
uv run --locked pytest tests/integration/test_plugin_distribution.py -q -m network
```

最后一条从实际 wheel 和冷 uv 缓存安装，工作目录没有源码树。它同时验证未授权拒绝、
主动发布、保存/移动/回收/恢复后的通知以及用户同名文件保留。固定 WAT、清单和构建脚本随测试维护，
不进入 Draft wheel。
