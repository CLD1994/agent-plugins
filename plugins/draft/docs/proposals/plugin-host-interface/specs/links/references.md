# 链接与目标识别

## 新增行为要求

### 插件标记引用

插件可以在受管页面的头部保存自己的数据，其中有些字段需要引用 Wiki 中的其他页面。例如，一个插件可以在 `pages/review.md` 中记录核对这份文档时参考了哪份资料。插件使用统一的标记声明对其他页面的引用，Draft 根据该标记识别引用的目标路径。

以下是 `pages/review.md` 的示例，`<插件完整 ID>` 代表该插件的完整标识：

```markdown
---
status: proposed
parent: index.md
plugins:
  "<插件完整 ID>":
    evidence:
      $page: "pages/background.md"
    remark: "pages/background.md"
---

相关讨论：[标记引用](../../../../discussions/plugin-architecture/plugin-architecture.md#页头引用使用统一标记)

# 资料核对

本页记录资料核对结果。
```

这里，`evidence` 引用资料页面，`remark` 是普通文字。两处虽然包含同一个路径，只有带有引用标记的值才表示对该页面的引用。Draft 不将头部引用计入正文 Markdown 链接，也不在正文链接查询中返回它。

### 验收场景

构造包含嵌套标记引用及同路径普通文字的插件数据，确认只将标记值解释为页面引用，且不计入正文链接或正文链接查询。
