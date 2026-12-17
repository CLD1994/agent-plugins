# 静态能力发现样本

这个样本只验证签名声明、当前授权和本机选择，不解释关系，也不生成汇总。
`probe.wat` 是可编译的普通 Wasm 模块，执行 `run` 会 trap。发现过程不应加载引擎；
CLI 集成测试另用导入检查器验证这一点。样本不随运行包交付。

`tests/integration/capability_support.py` 通过计数器的 `build.py` 构建带签名的清单与模块。
只用固定测试密钥，在各用例独立的已登记 Wiki 和 `XDG_STATE_HOME` 中安装。
清单在 `runtime` 中声明：

```json
{
  "uses": [{"name": "example.lookup", "major": 1}],
  "provides": [{"name": "example.lookup", "major": 1, "command": "query"}]
}
```

调用方只需 `uses`，提供方只需 `provides`；两者都不等于授权。
`provides.command` 必须是同一签名清单中已声明的命令。
接口名使用小写字母、数字、点或短横线，主版本为正整数。
命令编码尚在实验中，只供本分支评审。

管理命令都带 `--root` 和 `--experimental`。先安装、启用各自的完整插件身份，再授权：

```text
draft plugin grant CALLER --read pages --use example.lookup@1 --root WIKI --experimental
draft plugin grant PROVIDER --read pages --provide example.lookup@1 --root WIKI --experimental
draft plugin capabilities CALLER example.lookup@1 --scope pages --root WIKI --experimental
draft plugin select-capability CALLER example.lookup@1 --scope pages --provider PROVIDER --root WIKI --experimental
draft plugin select-capability CALLER example.lookup@1 --scope pages --clear --root WIKI --experimental
```

选择按本机 Wiki、调用方和接口保存，适用于该接口的后续发现；每次仍核对请求范围。
所选提供方停用、撤权或卸载时报告不可用，不自动切换到其他提供方。
重新安装不会恢复授权。选择提供方本身不授予权限；复制 Wiki 不带走这些本机记录。

| 发现状态 | 含义 |
| --- | --- |
| `available` | 当前登记快照中有唯一或明确选定的合格提供方。 |
| `ambiguous` | 多个提供方符合，尚未明确选择。 |
| `absent` | 没有兼容主版本的声明，也没有失效的既有选择。 |
| `unavailable` | 有兼容声明但当前不可用，或既有选择已失效。 |

发现只返回符合条件的提供方身份、版本、包摘要和入口，不读取页面或返回业务数据。
它不验证页面内容、运行状态或查询结果，更不能作为之后执行时免于重新授权的凭证。
插件间运行、第二跳拒绝、结果可见范围和查询证据传播仍由任务 04 接续实现。

在运行时目录运行：

```bash
uv run --locked pytest tests/unit/test_plugin_capabilities.py tests/integration/test_plugin_capabilities.py -q
uv run --locked pytest tests/integration/test_plugin_distribution.py -q -m network
```

第二条从同一个新构建 wheel 和冷 uv 缓存验收计数器、设置以及本能力发现入口；
计数器实际执行 Wasm，不把能力样本的静态发现计作真实查询执行。
