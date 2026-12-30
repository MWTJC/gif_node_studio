# 曲线画布右键菜单 bug 研究存档（已记录，未解决，2026-12-30）

> 状态：**已发现的 bug，暂未解决**。用户 2026-12-30 第三次复测：右键删点**依然**弹出节点右键菜单。
> 本文记录尝试过的三版修复、为什么都不够、当前假设与下一步排查方向。

## 现象

曲线节点（`curves`）画布上右键控制点：点被删掉（删点功能正常），但随后弹出**节点右键菜单**
（不是画布菜单）。左键加点 / 拖动 / 重置 / 背景预览 / 端点自由拖动均正常。

## 已尝试（ADR-0183 / 0184 / 0185，逐层升级拦截点）

| 版本 | 拦截点 | 思路 | 结果 |
|---|---|---|---|
| ADR-0183 | `ParameterPanel.contextMenuEvent` | QGraphicsProxyWidget 把 contextMenuEvent 直接发给内嵌根控件（面板），不按位置分派；面板按 `childAt` 转派最深子控件并 accept | 仍弹菜单 |
| ADR-0184 | `StudioViewer.contextMenuEvent` | NodeViewer 在 view 级无条件弹节点/画布菜单（`_items_near` 找节点），不调用 super 直接吞 | 仍弹节点菜单 |
| ADR-0185 | `MainWindow.eventFilter`（app 级）拦 `QEvent.ContextMenu` | 接收者或 `QApplication.widgetAt(globalPos)` 祖先带 `studio_node_id` → 转派并把事件吞掉（return True） | **仍弹节点菜单** |

## 关键事实（已实测）

- 内嵌组件在 Qt 里是**独立顶层窗口**：`node.panel.window()` = `_NodeGroupBox`（`isWindow()==True`，
  有自己的 `QWindow`：`_NodeGroupBoxClassWindow`），不在 `viewer.viewport()` 的子控件树里
  （`viewport().childAt()` 为 None，viewport children 为空）。
- `QGraphicsProxyWidget` 的嵌入窗口与画布 view 的窗口是不同 QWindow；右键菜单事件（`WM_CONTEXTMENU`）
  由 Windows 交给光标下的窗口，路由取决于那个窗口——未必经过主窗口的 `QApplication` 事件过滤器？
  （app 级 filter 只过滤 Qt 事件，理论上都过 `QApplication.notify`；但若该窗口的事件循环路径不同/
  事件不是从 QApplication 分发则看不到——**待验证**）。
- 项目里只有 NodeViewer.contextMenuEvent 会弹节点菜单（全仓 grep：`context_menu` 只有
  viewer.py:352 与应用侧无其他）。

## 下一步排查建议（按代价从低到高）

1. **加临时日志确认事件到底走到哪**：在 `MainWindow.eventFilter`（ContextMenu 分支）、
   `StudioViewer.contextMenuEvent`、`ParameterPanel.contextMenuEvent`、`CurveEditorWidget.contextMenuEvent`
   各打一行 `logger.info`（带 `type(obj).__name__` / `widgetAt(globalPos)` / `event.globalPos()`），
   实机右键一次看哪几个命中 —— 一分钟内能判断是「没收到事件」还是「收到了但没拦住在下的某一层」。
2. 若 app 级 filter 没收到：给**内嵌窗口根（`node.embedded.widget()` 的 _NodeGroupBox）安装
   eventFilter**（或 setContextMenuPolicy(CustomContextMenu) + 连接 customContextMenuRequested），
   在它自己的事件循环里拦截；也可在 `_bind_node` 里对 `node.panel.window().installEventFilter(self)`。
3. 若确认菜单来自库的 `context_menu_prompt` → `_on_context_menu_prompt` 弹 `BaseMenu.exec_`：
   临时在 `_on_context_menu_prompt`（graph 层，ui 可连 `graph.context_menu_prompt`）按「当前光标下
   是否内嵌面板」短路 return（需要拿到弹出位置——库 `viewer.contextMenuEvent` 用
   `self._previous_pos`，可在 `context_menu_prompt` 回调里读 `QApplication.widgetAt(QCursor.pos())`）。
4. 兜底（不推荐长期）：右键删点改成**左键双击删点**或给曲线画布加一个"删除选中点"小按钮，
   绕开右键菜单（用户已习惯右键删点则不建议）。

## 复现

实机：导入 `T_FAM_STANDBY_A_TYPEC_01.json` → 加「曲线」节点 → 在曲线上加点 → 右键该点 →
点消失且弹节点菜单。offscreen 测试覆盖不到（`QTest` 不能真实触发 Windows 的 `WM_CONTEXTMENU`
路由；现有单测只验证「事件被直接派给 eventFilter/控件」这条路径）。
