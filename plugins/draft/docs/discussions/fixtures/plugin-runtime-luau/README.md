# Luau / Wasmtime 合成挂钩复现

[结果与限制](../../plugin-runtime-benchmark.md)

在隔离工作目录复现。用固定版 Draft `05ffa7f` 的 Python 环境，给它添加独立目录中的官方 Wasmtime 51.0.0 wheel（`PYTHONPATH` 指向该目录，不覆盖当前安装）。将 [Luau 0.750](https://github.com/luau-lang/luau/commit/d87dca357ec377579c12e68651356f7d08fbedfb) 源码准备在另一个目录，切换到夹具目录执行：

```bash
bash build-luau.sh /absolute/path/to/luau
PYTHONPATH=/absolute/path/to/wasmtime-target /path/to/fixed-draft-python setup-fixtures.py
PYTHONPATH=/absolute/path/to/wasmtime-target /path/to/fixed-draft-python bench.py
```

仅 Linux x86‑64。运行会在夹具目录生成样本、Luau 适配器、编译缓存和 `results.json`，要保留原始观测请用临时目录复制夹具。样本是合成测量，只允许加载自建脚本和模块，不是产品沙箱。
