# 插件清单

插件包在 `manifest.json` 中声明自身能够提供的功能和需要的宿主能力。Draft 读取清单即可发现命令、检查依赖以及决定应在什么情况下启动插件，不需要先运行 Wasm。

## 文件格式

清单是 UTF-8 编码的 JSON 对象，大小不超过 64 KiB。不允许重复的对象键、非 JSON 数值、错误的数据类型或重复的声明标识。必须完整校验声明后才能登记包；清单与 Wasm 文件的签名由[安装](../installation.md#验证与登记)核对。字段描述权限需求，不包含实际授权、密钥、用户的本机路径或当前 Wiki 设置值。

## 顶层字段

| 字段 | 类型 | 是否必填 | 含义 |
| --- | --- | --- | --- |
| `interface` | 字符串 | 是 | 插件所需的 Draft 宿主接口版本。 |
| `name` | 字符串 | 是 | 插件自身名称，用于形成完整插件身份。 |
| `version` | 字符串 | 是 | 插件发行版本。 |
| `required_capabilities` | 字符串数组 | 否，默认 `[]` | 需要宿主提供的通用能力。 |
| `commands` | 对象数组 | 否，默认 `[]` | Agent 可以主动调用的公开命令。 |
| `events` | 对象 | 否 | 订阅其他事件、处理事件以及发布自身事件的声明。 |
| `hooks` | 对象数组 | 否，默认 `[]` | 核心操作执行前的扩展点及处理入口。 |
| `maintenance` | 对象 | 否 | 按当前 Wiki 状态处理尚未完成工作的入口。 |
| `settings` | 对象 | 否，默认 `{}` | 插件支持的 Wiki 设置字段。 |
| `dependencies` | 对象数组 | 否，默认 `[]` | 需要其他插件提供的能力。 |
| `provides` | 对象数组 | 否，默认 `[]` | 可供其他插件调用的公开能力。 |

字段按用途直接声明；不设仅用于容纳上述字段的 `runtime` 对象。省略可选的功能声明表示插件没有声明该功能，不要求每个插件提供公开命令。不能把 `null` 当成省略或默认空集合。当前接口按表中字段校验清单；未知的顶层字段或对象内部未声明的执行字段不予受理。

宿主接口版本根据[接口兼容性](#接口兼容性)核验；其他新增的可选字段只在相应接口版本明确支持时采用，未知的执行相关声明不能静默解释为已获准。

## 身份与版本

- `name`：长度 1–64，由小写英文字母、数字和短横线组成，以字母开头。完整插件身份不是作者自行填写的名称，而是由已验证的发布公钥及名称组成，采用 `ed25519:<公钥 SHA-256 小写十六进制摘要>/<name>`。这与[插件包身份与安装](../../specs/plugins/installation.md#插件包身份与安装)的身份核验一致。
- `version`：采用 [SemVer 2.0.0](https://semver.org/)（语义化版本），用于明确发行版及依赖版本范围。安装包摘要仍由签名内容计算，版本名称一致不代表包内容一定一致。
- `interface`：宿主接口的主版本和次版本，例如 `1.0`，不是插件发行版本，也不是后面声明的公开能力版本。

## 入口标识与授权声明

处理入口用字段 `handler` 声明，是插件内部用于分发业务处理的标识。其命名使用与插件名称相同的字符与长度限制。不同功能可以共用一个内部处理入口。宿主通过 Wasm 的 `run` 执行，并在 [调用上下文](wasm-abi.md#宿主函数)中交付已匹配的入口及调用阶段。仅声明内部入口不会使它成为 Agent 可调用的命令。

`required_capabilities` 为插件要求的宿主能力名称，例如 `pages.read`、`pages.metadata.write`、`derived.publish`、`settings.read`。宿主在启用和执行前核实相应能力是否受到支持及是否取得有效授权；同一名称不得重复，未知必需能力不得执行。实际授权的 Wiki、目录、页面、调用范围与写入归属由本机配置确定，不写进签名清单。[Wiki 授权](../../specs/plugins/management.md#wiki-授权)规定这一边界。

## 公开命令

`commands` 数组中的每个对象包含：

| 字段 | 类型 | 是否必填 | 说明 |
| --- | --- | --- | --- |
| `name` | 字符串 | 是 | 给 Agent 使用的命令名称；同一插件内唯一，命名规则同 `name`。 |
| `handler` | 字符串 | 否，默认与 `name` 相同 | 插件内部执行该命令的入口；只有需要映射到不同内部入口时才声明。 |
| `summary` | 字符串 | 是 | 说明调用命令的目的，非空。 |
| `arguments` | 对象数组 | 否，默认 `[]` | 命令接收的参数声明。 |
| `effects` | 字符串数组 | 否，默认 `[]` | 面向 Agent 的效果说明，不是权限声明。 |

每个参数对象有 `name`（字符串，命令内唯一）、`type`（字符串，`string` 表示 UTF-8 文本）、`required`（布尔值，必填）。命令说明和每条效果说明均为非空字符串。必填参数未提供、未声明参数出现、类型不匹配、重名或宿主不支持的参数类型均拒绝，不做隐式转换。没有默认值的可选参数可以省略。命令发现只显示声明，不运行内部入口；[Agent 使用插件](../../specs/operations/requests.md#agent-使用插件)约束公开入口的行为。

## 事件

`events` 对象可以包含：

| 字段 | 类型 | 是否必填 | 说明 |
| --- | --- | --- | --- |
| `subscriptions` | 字符串数组 | 否，默认 `[]` | 插件关注的事件标识。 |
| `handler` | 字符串 | 与非空订阅一起必填 | 收到一组通知时执行的内部处理入口，不依赖 `commands`。 |
| `publishes` | 字符串数组 | 否，默认 `[]` | 该插件可能发布的自有事件短名。 |

核心事件标识为 `page.created`、`page.updated`、`page.moved`、`page.trashed`、`page.restored` 和 `links.changed`。插件事件使用 `<完整插件身份>#<事件短名>` 作为订阅标识；事件短名在发布者自己的命名空间内唯一，采用与名称相同的字符限制。声明发布时只写事件短名，宿主据已核验的插件身份形成完整标识，插件不能冒充核心或其他发布者。订阅和发布列表内不允许重名。例如，标签插件声明 `publishes: ["tags-changed"]`，订阅它的插件使用该标签插件的完整身份加 `#tags-changed` 作为订阅标识；不是直接订阅另一个插件自报的短名。

订阅列表非空时必须有处理入口，空订阅不能单独导致运行。同一次核心操作产生多类通知时，宿主把匹配且获准的通知组合为一个输入，调用 `handler` 一次。处理器从调用上下文读取事件，不从清单接收固定路径参数；与不同 Wiki 有关的参数通过 `settings` 取得。实际通知及发布的授权边界见[插件事件](../../specs/plugins/events.md#插件事件)，后置调度见[核心通知与插件事件](../dispatch.md#核心通知与插件事件)。

## 操作前的扩展点

`hooks` 数组声明前置处理器。每个对象包含：

| 字段 | 类型 | 是否必填 | 说明 |
| --- | --- | --- | --- |
| `point` | 字符串 | 是 | Draft 公开的前置扩展点标识，必须由宿主支持。 |
| `handler` | 字符串 | 是 | 匹配该点位时执行的内部入口。 |
| `actions` | 字符串数组 | 是 | 请求的前置处理权限：`observe`、`reject`、`modify`。 |

`observe` 表示请求执行前置处理，`reject` 表示提出拒绝，`modify` 表示提出拟操作修改。拒绝与修改不隐含授权；若声明后两项，仍须声明前置处理并由维护者分别授权，宿主核对实际权限。重复或未知的动作声明拒绝；不支持的点位不登记。前置处理器只获得与当次操作及授权有关的数据和提议通道，不能借处理入口直接完成核心事务。预演复用该入口但设置无副作用的阶段限制。例如，文档摘要检查处理器可以声明：

```json
{
  "hooks": [
    {
      "point": "page.create.before",
      "handler": "check-summary",
      "actions": ["observe", "reject"]
    }
  ]
}
```

`page.create.before` 表示页面创建前的检查；具体点位与所允许的操作须在扩展点契约中定义。[操作前的插件扩展点](../../specs/operations/execution.md#操作前的插件扩展点)和[预演和实际执行](../../specs/operations/execution.md#预演和实际执行)约束这些声明。

## 自动维护

`maintenance` 为对象，仅包含必填的 `handler`（字符串）。它指向根据当前 Wiki 内容继续处理尚未完成工作的内部入口。声明维护不会建立定时器、安装后台服务或自动授予运行权限；宿主根据[限时处理与补办](../../specs/plugins/maintenance.md#限时处理与补办)选择维护机会。维护入口不依赖公开命令或必须订阅某个页面事件。

## Wiki 设置

`settings` 为以字段名为键的对象；每个值为设置声明：

| 字段 | 类型 | 是否必填 | 说明 |
| --- | --- | --- | --- |
| `type` | 字符串 | 是 | `string` 为普通文本，`wiki-path` 为当前 Wiki 内的相对路径，`page-path` 为当前 Wiki 中的 Markdown 页面路径。 |
| `required` | 布尔值 | 是 | 该设置是否必须由使用者提供。 |

设置字段名遵循名称的命名规则，值由 Wiki 中的普通设置文件提供，且必须符合声明的类型。清单不保存某个 Wiki 的设置值。路径不接受绝对路径或越过当前 Wiki；取得设置中的路径也不授予对目标的操作权限。插件调用设置读取接口前需有相应能力和绑定，缺少必填设置、无法核实的设置文件、非法类型或未声明字段均不能被解释成有效设置。[设置与本机状态](../../specs/plugins/management.md#设置与本机状态)决定了清单与具体 Wiki 配置的边界。

## 插件依赖

`dependencies` 数组的每项使用以下两种结构之一：

### 依赖具体插件

- `plugin`：完整插件身份字符串。
- `version_range`：发行版本要求对象。可以只含 `exact`（一个 SemVer 版本），或包含 `min`（包含下界）、`max_exclusive`（不包含上界）中的至少一个，不能混用；提供两界时下界必须小于上界。版本比较采用 SemVer 的版本优先级。
- `capabilities`：非空数组，每个对象包含所需的 `name`（接口名称）和 `major`（接口主版本，正整数，最大 2^31−1）。
- `required`：布尔值，必填，表示缺失时是否阻止插件运行。

### 依赖可替换接口

- `interface`：包含 `name` 和 `major` 的对象。
- `required`：布尔值，必填。

两种依赖互斥；接口名称为由小写英文字母、数字以及点或短横线分隔的标识，以字母开头，不超过 128 字符。接口主版本不等于插件发行版。不得重复声明同一具体依赖及能力，或针对同一接口声明互相矛盾的要求。清单不决定当前 Wiki 采用的实际提供方，也不自动安装依赖。[依赖的声明](../../specs/plugins/dependencies.md#依赖的声明)和[检查与选择](../../specs/plugins/dependencies.md#检查与选择)约束解析方式。

例如，某个标签插件可以具有一个必需的具体插件依赖以及一个可选的文本规范化接口依赖：

```json
{
  "dependencies": [
    {
      "plugin": "ed25519:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef/text-store",
      "version_range": {"min": "1.2.0", "max_exclusive": "2.0.0"},
      "capabilities": [{"name": "text.lookup", "major": 1}],
      "required": true
    },
    {
      "interface": {"name": "text.normalize", "major": 1},
      "required": false
    }
  ]
}
```

此处完整身份中的摘要仅用于表现格式，不代表真实发布者。

## 公开能力

`provides` 中每个对象包含：

| 字段 | 类型 | 是否必填 | 说明 |
| --- | --- | --- | --- |
| `name` | 字符串 | 是 | 公开能力的接口名称。 |
| `major` | 整数 | 是 | 接口主版本，限制同依赖中的接口主版本。 |
| `handler` | 字符串 | 是 | 处理能力请求的内部入口，不必是公开命令。 |
| `input_schema` | JSON 对象 | 是 | 请求参数的数据结构。 |
| `result_schema` | JSON 对象 | 是 | 成功返回的业务结果结构。 |
| `operations` | 字符串数组 | 否，默认 `[]` | 该能力可能使用的宿主数据及操作能力，包括间接调用可能产生的操作。空数组表示仅计算，不操作 Wiki 数据或产生外部效果。 |

同一插件不重复提供同名同主版本接口。输入和结果使用 [JSON Schema 2020-12](https://json-schema.org/draft/2020-12/json-schema-core) 描述；清单携带的结构定义必须能够在本地校验，禁止为解析结构访问网络或加载包外引用。宿主在调用提供方之前检查输入，在向调用方交付成功结果之前检查结果。实际执行不得超出该能力声明的操作范围、提供方自身授权及当前能力调用授权；声明可能执行写入并不授予写入。

例如，规范化名称的能力只计算字符串，不需要读取或写入 Wiki：

```json
{
  "provides": [
    {
      "name": "text.normalize",
      "major": 1,
      "handler": "normalize-text",
      "input_schema": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": false
      },
      "result_schema": {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": false
      },
      "operations": []
    }
  ]
}
```

能力的执行及组合边界见[插件能力调用](../../specs/plugins/capabilities.md#调用与授权)。

## 接口兼容性

清单的 `interface` 是宿主接口版本的唯一声明，采用 `主版本.次版本` 格式，不再另设 `runtime.abi`。Draft 依据受支持的接口主版本确定 Wasm 导入模块；例如 `1.0` 和兼容的 `1.x` 使用 `draft_1`，未知主版本拒绝安装或运行。次版本仍用于核对插件要求的功能是否受到宿主支持。

安装核对签名与清单，不执行 Wasm。链接插件时检查它实际声明的导入模块、函数名及函数类型与该主版本的约定是否匹配；不设置旧模块别名。

旧实验清单仍由显式兼容入口按其原格式识别，不因 `interface` 相同而获得正式包的执行资格。原有回执的独立查证不要求原插件重新安装或运行。

宿主接口版本、插件自身版本和插件提供能力的版本表示不同的兼容关系，不得以其中一种版本替代另一种版本检查。与[接口兼容与升级](../../specs/plugins/installation.md#接口兼容与升级)的行为对应；运行入口及函数约定见[Wasm ABI](wasm-abi.md)。

## 完整清单示例

一个页面计数插件既提供 Agent 主动刷新命令，也在页面新增或回收时更新计数，并提供按现状补办的维护入口。主动命令由 `refresh` 处理，事件和维护共用内部入口 `update-count`，后者不需要公开成命令。不同 Wiki 可以在各自设置中指定统计范围和结果页面。

```json
{
  "interface": "1.0",
  "name": "topic-counter",
  "version": "0.1.0",
  "required_capabilities": [
    "pages.read",
    "derived.publish",
    "settings.read"
  ],
  "commands": [
    {
      "name": "refresh",
      "summary": "重新统计指定主题的页面数量",
      "arguments": [
        {
          "name": "topic",
          "type": "string",
          "required": true
        },
        {
          "name": "target",
          "type": "string",
          "required": true
        }
      ],
      "effects": [
        "读取主题页面并保存统计结果"
      ]
    }
  ],
  "events": {
    "subscriptions": [
      "page.created",
      "page.trashed"
    ],
    "handler": "update-count"
  },
  "maintenance": {
    "handler": "update-count"
  },
  "settings": {
    "topic": {
      "type": "wiki-path",
      "required": true
    },
    "target": {
      "type": "page-path",
      "required": true
    }
  }
}
```
