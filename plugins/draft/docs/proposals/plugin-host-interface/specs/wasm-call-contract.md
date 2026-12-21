# Draft 与 Wasm 插件如何交换数据

本页为[首版接口评审](stable-interface-review.md)的二进制接口部分。它描述调用约定及验收条件；命名切换和旧包退出另行验收。清单中宿主接口版本、插件自身版本和插件提供的能力版本分别表示不同的兼容关系。

## 调用约定

- 插件导出 `run() -> i32`；使用字节接口时，还须导出一块名为 `memory` 的线性内存。宿主在实例化前核对 `run` 签名。插件可在模块初始化中初始化自身的数据，但不能调用 Draft 接口；只有合法的 `run` 正在执行时，宿主才受理这些请求。Draft 不提供 WASI、任意文件访问或网络接口。
- 下表的参数和返回均为 `i32`。 `(p,n)` 表示从偏移 `p` 读取 `n` 字节，`(out,cap)` 表示从偏移 `out` 开始最多写入 `cap` 字节。文本与 JSON 使用 UTF-8；字符串不以 NUL 结尾。输出成功时返回实际写入的字节数。能表示成 `i32` 不等于范围合法，字节区间必须位于内存内，单段最多 1 MiB。
- 输出容量小于结果时，宿主报 `plugin.buffer_too_small` 并结束本次调用，不写部分结果。越界报 `plugin.memory_invalid`。这不是试探结果长度的接口；插件为可能的结果准备足够的容量。只读能力查询可在取得结果后才能判断是否放得下，但已知输出范围无效，或容量为 0 时，不启动提供方。系统回收要求输出容量至少为 512 字节；宿主在提交外部工作前核对。
- `run` 返回 0 表示正常退出，其他值记为 `plugin.guest_failed`。宿主函数报错时终止 Wasm 调用；失败不撤销此前独立确认的效果。Agent 用原调用编号查证，不从最终退出码猜测是否落盘。模块加载、运行预算、权限和数据错误分别报告。

## 宿主函数

路径均是相对于当前 Wiki 的路径，只有调用已有权限且符合该函数的作用范围才会受理。

| 函数与参数顺序 | 输入、返回和可能发生的事 |
| --- | --- |
| `argument(name,n,out,cap)` | 按命令参数名返回 UTF-8 参数值；没有该参数时报错。 |
| `context(out,cap)` | 返回对象：命令名 `command`、原调用编号 `invocation_id`、`notices`；作为能力查询提供方执行时另有 `query_scope`。通知只含变更类型、页面路径和操作编号；涉及页面需具备读取权限。 |
| `setting(name,n,out,cap)` | 返回清单已声明且获准读取的设置值。Wiki 设置文件是计算依据，不改写文件。 |
| `pages(prefix,n,exclude,m)` | 搜索获准范围内的 Markdown 页面，排除指定页面，返回仅在本次调用内有效的查询句柄。宿主记住这次搜索所依赖的目录内容。 |
| `page_count(handle)` | 返回查询结果的页面数。 |
| `page_path(handle,index,out,cap)` | 以从 0 开始的位置返回 Wiki 相对路径。无效句柄或下标报错。 |
| `page_read(handle,index,out,cap)` | 返回该位置的页面内容；读取纳入本次计算的依据。 |
| `page_links(path,n,out,cap)` | 返回 JSON 数组，每项为 `path`、`anchor`、`label`，只包括仍在获准范围内的库内 Markdown 链接。外部 URL 和页头字段不是正文链接。 |
| `metadata_read(path,n,mode,out,cap)` | `mode=0` 返回当前插件在该页拥有的字段组成的 JSON 对象；`mode=1` 返回包括原页头在内的整页字节。两种模式均要求有权读取该页。模式不同，记录的计算依据也不同。其他模式报错。 |
| `metadata_update(json,n)` | 提交由 `{page,fields}` 对象组成的非空数组；每页最多出现一次，只能写获准的插件字段。一次调用最多提交一批，页数上限由 Wiki 配置，超限不写任何一页。成功返回 0；执行效果按原批次查询。 |
| `publish(path,n,body,m)` | 提交一个派生页的 UTF-8 内容；Draft 核对授权、页面归属和读过的依据。成功返回该效果在本次调用中的位置（从 0 开始）；是否写出新内容与插件退出状态分别查证。 |
| `capability_query(json,n,out,cap)` | 输入 `{name,major,scope,arguments}`；返回 `{status,result}`。非 `ok` 时 `result` 为 null，状态区分 `absent`、`ambiguous`、`unavailable` 和 `failed`。最多转交一层，提供方只能在双方授权交集内读取。 |
| `capability_result(json,n)` | 能力提供方保存一次 JSON 结果，返回 0；普通命令不能调用。没有读取依据的结果不作为已确认查询结果返回给调用方。 |
| `emit_notice(kind,n,path,m)` | 在处理已确认操作的通知时，插件可暂存它已声明、获准发布且能够关联到本次读取和原操作的域通知。返回 0 只表示宿主受理该通知，不表示订阅者已完成。 |
| `trash_candidates(maximum,out,cap)` | `maximum` 为 1–128；返回符合时间和授权范围的候选数组，字段为 `trash_id` 和 `path`，不移动文件。 |
| `trash_inspect(id,n,out,cap)` | 查证一个获准条目，返回 `{trash_id,path}`，不发起交接。 |
| `trash_handoff(id,n,out,cap)` | 向系统回收站提交单条获准条目；返回 `trash_id`、`attempt`、`invocation`、`status`。已接收待收尾与确认完成不同；超时不视为未移交。同一调用不能直接重送来确定结果。 |

## 正式版本如何生效

正式首个导入模块建议使用 `draft_1`，与当前实验模块分开。宿主根据格式和声明核验，不把不同名字当成同一 ABI，也不推断已安装实验包可以运行在正式入口。旧回执仍由其独立查询入口读取，不加载旧模块。引入正式模块时，同时验收清单、首次安装与显式升级、调用和自动调度；再决定该分支何时撤掉实验执行入口。不因此替换日用版或自动迁移 Wiki。

[实施与验收](../../../../../../.scratch/draft-plugin-host/issues/12-stable-interface-review.md)
