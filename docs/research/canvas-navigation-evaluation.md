# 画布平移交互评估（2026-12-29）：沿用 NodeGraphQt 内置 Alt+左键 / 中键；「自动」改绑 F5

> 结论先行：用户报的三条问题成立，另查出两处同源缺陷（中键按端口误起拖线；空格长按自动重复翻转「自动」）。
> 第一轮曾实现「中键前置拦截 + 空格临时抓手」并验证通过，**用户实机反馈空格 + 拖仍不稳**（按住空格期间
> 画布还有滚轮、点击等复合事件，自写装填状态还受焦点影响），裁定**不重复造轮子**：画布平移沿用库的
> Alt+左键 / 中键，项目不做自定义鼠标接管；「自动」由空格改绑 F5。决定与回退经过见
> ADR-0175。将来若要空格，走「把库的 ALT 状态改绑空格」，不另写事件处理。

## 1. 现状实测（离线探针，offscreen；脚本 `.tmp/probe_*.py`，gitignore）

画布 = `StudioViewer`（`src/gif_node_studio/ui/studio_viewer.py`，只重写建线前校验）+ NodeGraphQt 0.6.44 `NodeViewer`。

| 用例 | 库现状实测 | 说明 |
|---|---|---|
| 空白处中键拖 +80,+50 | 视图中心场景位移 `(-80.49, -50.31)` | 内容跟手（方向正确） |
| 节点中心中键拖 | `view_delta=(0, 0)`，节点不动 | 节点上方不能平移 |
| 节点右缘外 0 / 5 / 10 / 15 / 20 px 中键 | 全 `(0, 0)` | 失效区是节点外 20 场景像素命中区 |
| 节点右缘外 25 px 中键 | `(-80.49, -50.31)` | 失效区边界 |
| 节点上 10 px / 左 10 px | 平移 | 命中区不对称（`_items_near` 的 rect 是光标左上 20×20） |
| 节点下 10 px / 右 10 px | 不平移 | 同上 |
| 背景框上中键 | 平移 | 库对 `BackdropNodeItem` 直接跳过 |
| **Alt+左键拖（空白 / 节点体）** | 均 `(-80.49, -50.31)` | 库自带平移路径；无界面提示 |
| 中键按在端口上 | `_start_port` 置位、`_LIVE_PIPE` 显示；中键松手不结束（`sceneMouseReleaseEvent` 对中键直接返回），残留 live pipe 直到下次左键点击 | 库缺陷 |
| 空格（MainWindow 内） | `auto_action` 翻转 False → True → False | 空格 = 切换自动（ADR-0027） |
| 空格自动重复 ×5 | 又翻回 True（奇数翻转） | 过滤器不查 `isAutoRepeat` |
| 焦点在节点库输入框 + 空格 | 不被吃（放行给输入框） | 按设计 |
| 工具栏「自动」按钮 | `shortcuts()==[]`、tooltip=`自动` | 空格绑定界面上不可见 |

根因都在库 / 事件过滤器，业务层无涉：

- `NodeGraphQt/widgets/viewer.py:422–436`：`mousePressEvent` 里 `_items_near(map_pos, None, 20, 20)` 命中
  任何非背景框节点就 `self.MMB_state = False` → `mouseMoveEvent` 的平移分支不再进入。PyPI 最新即
  0.6.44，GitHub master 该行仍在，等上游无望。
- `viewer.py` `sceneMousePressEvent`（814 起）不看按键：中键按在端口上仍 `start_live_connection`；
  松手时 `sceneMouseReleaseEvent`（902）对 `MiddleButton` 直接跳过，于是不结束。
- 库的平移出口一个：`_set_viewer_pan`；触发条件 = `MMB_state`（中键）或 `LMB_state and ALT_state`
  （Alt+左键）。`ALT_state/CTRL_state/SHIFT_state` 由 `viewer.keyPressEvent/keyReleaseEvent` 按
  `event.modifiers()` 维护。
- `src/gif_node_studio/ui/ui.py:634–645`（改前）：应用级 `eventFilter` 吃 `KeyPress Space` 调
  `auto_action.toggle()`，无 `isAutoRepeat` 过滤；放行名单只有 4 类文本输入。

## 2. 同类先例（官方手册）

| 工具 | 中键拖 | 空格 + 左键 | 备注 |
|---|---|---|---|
| Godot 2D 编辑器 | ✅ 默认 | ✅（另有 G 平移模式；空格单独平移需开 Simple Panning） | 右键拖也可平移；滚轮缩放/平移可切换。docs.godotengine.org `introduction_to_2d` |
| Krita | ✅ | ✅ | Pan Tool 页列两条热键。docs.krita.org `reference_manual/tools/pan` |
| GIMP | ✅ | ✅（按住 Spacebar 移动鼠标） | docs.gimp.org `gimp-image-window` |
| Tiled | ✅ 按住 | ✅ 按住 | 「Middle Click or Space Bar - Hold to pan the map view」 |
| Aseprite | — | ✅ Spacebar + 左键拖 | aseprite.org/docs/basics |
| Photoshop | 官方页未列 | ✅ 按住空格临时切抓手（H） | helpx.adobe.com `hand-tool` |
| Figma | — | ✅ Space + 点击拖 | 另 H 抓手、触控板双指滑动。help.figma.com `30925881896727` |
| KiCad PCB | ✅ 中键（默认含右键） | — | docs.kicad.org/9.0 `pcbnew` |
| Altium Designer | 无（右键拖） | — | 官方教程 |
| Blender（Image Editor） | ✅ MMB 拖 | — | 3D 视口 Shift+MMB。docs.blender.org `editors/image/navigating` |

## 3. 落地决定（详见 ADR-0175）

- **平移沿用库**：`StudioViewer` 不覆盖鼠标事件，Alt+左键（与库原样的中键）即平移；实查 Alt+左键在空白 /
  节点体 / 端口 / 内嵌面板上都有效（`ALT_state` 时 `mousePressEvent` 提前 return，不下发场景）。
- **「自动」改绑 F5**：`actions.py` 的 `auto` ActionDef `shortcut="F5"`（QAction 快捷键；工具栏按钮保留）；
  应用级过滤器只剩 Paint 计数与 ShortcutOverride 放行，空格不再被吞、不再绑定。
- **已回退、不要再做**：中键前置拦截、空格装填 / 卸下临时抓手、`mouseDoubleClickEvent` 接管及其辅助方法
  （见 §4）。
- **将来要做空格**：把库的 `ALT_state` 改绑到 Space（沿用库的平移链路），不另写鼠标接管。

## 4. 验证

- 探针（回退后，Alt+左键，库内置路径）：空白 / 节点体 / 端口 / 内嵌面板上都平移（拖 80,50 →
  `view_delta≈(-80.5,-50.3)`，内容跟手），节点不动、选中不变、撤销栈不变、端口不起拖线；空白处中键仍平移。
  平移是库行为、本轮未改库代码，故只留探针记录、不进回归用例。
- 回归 `tests/test_canvas_navigation.py` 5 条（`@pytest.mark.decision("175")`）：`StudioViewer` 无鼠标事件
  覆盖、无空格平移接口；`ACTIONS["auto"].shortcut == "F5"` 且无动作绑定 Space；`eventFilter` 源码不再出现
  `Key_Space` / `auto_action`、空格 KeyPress/KeyRelease 返回 False、auto 不变；`trigger()` 切换 auto 与
  `auto_mode`。
- `uv run pytest -q`：391 passed（基线 386 + 5），连跑 3 次稳定。
- 用例陷阱（已处理，套件既有脆弱点）：无头整套测试里新增一个「建隐藏 MainWindow」的模块就会让后续模块构造
  MainWindow 时段错误（栈在 `ui.py` `_pump_startup_events`）——在 master 工作树同位置塞一个只有
  `MainWindow(...)` fixture 的空模块即可复现（与 ADR-0175 改动无关；去掉 `test_autosave` / `test_apng_preview_player`
  / `test_app_entry_spawn_guard` 任一即不再复现，属阈值型累积脆弱）。因此本模块测试做成「零残留」：不建顶层
  StudioViewer、不 `show()`、不做事件泵、不在窗口里建节点；模块级隐藏 MainWindow 收尾 `worker.shutdown()`
  + `close()` + `shiboken6.delete(win)` 确定性销毁。

### 4.1 回退经过（第一轮实现，用户实机否决）

第一轮（分支 commit `e877611` / `3242deb`）实现并单测通过：`StudioViewer` 前置拦截中键（含双击
`mouseDoubleClickEvent` 补丁）任意位置平移、空格装填 / 卸下临时抓手（按下装填、松开卸下、忽略
`isAutoRepeat`、放行文本 / 按钮 / 下拉 / 弹窗 / 标题就地编辑）、光标张开手 / 握拳、窗口失活卸下；
当时 20 条用例 + 全量 406 passed。

用户实机反馈「空格 + 左键拖动仍不稳，问题依旧」，并指出按住空格期间画布可能同时有滚轮、点击等复合事件，
自写状态机风险高。定位到的两个现实约束：

- 空格装填依赖焦点：焦点在数值框（`QAbstractSpinBox`）、按钮、下拉、或场景标题就地编辑时按设计让出空格
  ——而调节节点参数后焦点通常就在数值框里，空格根本不会装填（单测只覆盖了焦点在画布的情形）。
- 首次缺陷（「拖 → 松 → 迅速再按 → 再拖」失效）根因是 Windows 对双按窗口内第二次按下只发
  `WM_LBUTTONDBLCLK`（Qt 只投递 `MouseButtonDblClick`、无 Press）；补丁修复后该场景通过，但用户实机
  仍不稳，说明自写接管路径的边界远多于单测能覆盖的范围。

据此回退全部自定义平移接管，只保留「自动」改绑 F5。

## 5. 未做 / 后续

- 把库的 Alt 改绑空格（用户提出的将来路线）；中键缺陷（节点 20px 命中区、端口误起拖线）的接管修补。
- 触控板双指滚动仍走 `wheelEvent` → 缩放（`docs/research/touch-input-feasibility.md` §4.2 口径），另议。
- 触屏 Phase 1（`TouchNodeViewer` 双指平移 / 捏合缩放、长按右键）仍未做。

## 6. 来源

- Godot `introduction_to_2d`：https://docs.godotengine.org/en/stable/tutorials/2d/introduction_to_2d.html ；`EditorSettings`：https://docs.godotengine.org/en/stable/classes/class_editorsettings.html
- Krita Pan Tool：https://docs.krita.org/en/reference_manual/tools/pan.html
- GIMP Image Window：https://docs.gimp.org/3.0/en/gimp-image-window.html
- Tiled Keyboard Shortcuts：https://doc.mapeditor.org/en/stable/manual/keyboard-shortcuts/
- Aseprite Basics：https://aseprite.org/docs/basics
- Photoshop Hand tool：https://helpx.adobe.com/photoshop/using/tool-techniques/hand-tool.html
- Figma Navigate Design files：https://help.figma.com/hc/en-us/articles/30925881896727-FD4B-Navigate-Figma-Design-files
- KiCad 9 PCB Editor：https://docs.kicad.org/9.0/en/pcbnew/pcbnew.html
- Altium 创建并配置 PCB 文档：https://www.altium.com/documentation/altium-designer/tutorial-creating-configuring-pcb-document
- Blender Image Editor Navigating：https://docs.blender.org/manual/en/latest/editors/image/navigating.html
