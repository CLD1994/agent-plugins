# pytest 使用说明

## 按标识排除测试用例

pytest 以本次运行确定的根目录（`rootdir`）为起点，给每个用例生成标识。拿不准 `--deselect`（排除用例）后面该填什么时，保留正式运行的工作目录、测试路径和配置，暂时去掉这项排除条件，在命令中加上 `--collect-only -q` 列出用例。把目标用例在清单中的完整标识复制给 `--deselect`。[pytest 对用例标识的说明](https://docs.pytest.org/en/stable/reference/customize.html#initialization-determining-rootdir-and-configfile)

`--deselect` 按标识的前缀匹配。要排除参数化测试中的某一组输入，应保留标识末尾的 `[参数]`。如果几个用例名称相近，拿不准会排除哪几项，可以带上排除条件再列一次，核对留下的用例。[pytest 命令行参数说明](https://docs.pytest.org/en/stable/reference/reference.html#cmdoption-deselect)
