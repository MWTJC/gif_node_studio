# NodeGraphQt 显示层修复（`StudioNodeItem`）

> 原文档章节：`TECHNICAL.md` §7。

两处 0.6.44 默认布局缺陷，通过**继承**修复：`BaseNode.__init__(qgraphics_item=...)` 是官方扩展点，
`StudioNode.__init__` 传入 `StudioNodeItem(NodeItem)` 子类，无需 monkeypatch。

## 节点宽度被标题撑大（已修复）

- 原公式：`width = port_width + max(标题宽, 端口标签宽) + padding + widget宽`
  —— 标题宽度被**无条件累加**，每多一个字节点等宽变宽；0.6.44 全库无文字省略机制。
- 修复公式：`width = port_width + max(标题宽, 端口标签宽 + widget宽) + padding`
  —— 标题只在比整体内容更宽时才撑大节点；标题比内容短时节点宽由内容决定，标题居中且余量充足。
- 实测：修复前「视频输入」421 px /「静态图片序列输入」469 px（Δ=标题差 48）；
  修复后两者均 365 px；超长标题（356 px）节点 403 px（标题比内容宽时才增长，且完整显示）。

## 单侧端口节点 widget 不居中（已修复）

- 原 `_align_widgets_horizontal`：仅输出 → 贴左（`rect.left()+10`）；仅输入 → 贴右；双侧 → 居中。
- 修复：无条件 `x = rect.center().x() - widget宽/2` 且 `setTitleAlign('center')`。
- 实测：修复前 输出型 −53.5 px、输入型 +53.5 px；修复后均为 0。

## 已知边界

- NodeGraphQt 的 `PropertyChangedCmd` 对非自定义属性 `name` 不触发 `draw_node`，
  因此**重命名不会重新布局节点尺寸**（尺寸在创建时定型）——属于库行为，当前接受。
- **参数撤销不刷新面板控件**：`PropertyChangedCmd` 撤销/重做只写模型属性
  （`model.set_property`），不回调 `EmbeddedPanelWidget.set_value`，因此撤销滑条/裁剪
  拖拽后，滑条位置与裁剪红框仍停留在撤销前状态（`node.params` 亦不回滚，仅在下次
  参数变化/克隆/读预设时重新同步）——既有行为，接受。
