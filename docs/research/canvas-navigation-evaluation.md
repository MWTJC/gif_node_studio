# 画布平移交互评估（2026-12-29）：中键任意处平移 + 空格临时抓手，「自动」改绑 F5

> 结论先行：用户报的三条问题全部成立，另外查出两处同源缺陷（中键按在端口上误启动拖线并残留 live pipe；
> 空格长按自动重复会反复翻转「自动」）。落地方案见 ADR-0175：中键在 `StudioViewer`
> 里前置拦截、任意位置平移；空格从「切换自动」改为「装填 / 卸下画布临时抓手」；「自动」改绑 F5。
> 本轮不做：右键平移、常驻抓手工具、滚轮语义变更、触控板双指滚动区分（另议）。

## 1. 现状实测（离线探针，offline offscreen；脚本 `.tmp/probe_*.py`，gitignore）

画布 = `StudioViewer`（`src/gif_node_studio/ui/studio_viewer.py`）+ NodeGraphQt 0.6.44 的 `NodeViewer`。

| 用例 | 现状实测 | 说明 |
|---|---|---|
| 空白处中键拖 +80,+50 | 视图中心场景位移 `(-80.49, -50.31)` | 内容跟手（方向正确） |
| 节点中心中键拖 | `view_delta=(0, 0)`，节点不动 | 节点上方不能平移 |
| 节点右缘外 0 / 5 / 10 / 15 / 20 px 中键 | 全 `(0, 0)` | 失效区是节点外 20 场景像素命中区 |
| 节点右缘外 25 px 中键 | `(-80.49, -50.31)` | 失效区边界 |
| 节点上 10 px / 左 10 px | 平移 | 命中区不对称（`_items_near` 的 rect 是光标左上 20×20） |
| 节点下 10 px / 右 10 px | 不平移 | 同上 |
| 背景框上中键 | 平移 | 库对 `BackdropNodeItem` 直接跳过 |
| 节点中心 Alt+左键拖 | `(-80.49, -50.31)` | 库内第二条平移路径，界面无任何提示 |
| 中键按在端口上 | `_start_port` 置位、`_LIVE_PIPE` 显示；中键松手不结束（`sceneMouseReleaseEvent` 对中键直接返回），残留 live pipe 直到下次左键点击 | 新增缺陷 |
| 空格（MainWindow 内） | `auto_action` 翻转 False → True → False | 空格 = 切换自动（ADR-0027） |
| 空格自动重复 ×5 | 又翻回 True（奇数翻转） | 新增缺陷：过滤器不查 `isAutoRepeat` |
| 空格装填：拖 → 松 → 迅速再按 → 再拖 | 第二次按下 Qt 只发 `MouseButtonDblClick`（无 Press）→ 不平移 | 用户实测缺陷，补丁 `mouseDoubleClickEvent` 已修（§4.1） |
| 焦点在节点库输入框 + 空格 | 不被吃（放行给输入框） | 按设计 |
| 工具栏「自动」按钮 | `shortcuts()==[]`、tooltip=`自动` | 空格绑定界面上不可见 |

根因都在库 / 事件过滤器，业务层无涉：

- `NodeGraphQt/widgets/viewer.py:422–436`：`mousePressEvent` 里 `_items_near(map_pos, None, 20, 20)` 命中
  任何非背景框节点就 `self.MMB_state = False` → `mouseMoveEvent` 的平移分支不再进入。PyPI 最新即
  0.6.44，GitHub master 该行仍在，等上游无望。
- `viewer.py` `sceneMousePressEvent`（814 起）不看按键：中键按在端口上仍 `start_live_connection`；
  松手时 `sceneMouseReleaseEvent`（902）对 `MiddleButton` 直接跳过，于是不结束。
- `src/gif_node_studio/ui/ui.py:634–645`（改前）：应用级 `eventFilter` 吃 `KeyPress Space` 调
  `auto_action.toggle()`，无 `isAutoRepeat` 过滤；放行名单只有 4 类文本输入（焦点在
  `QPushButton` / `QComboBox` 上时空格被抢）。
- 场景标题就地重命名（节点 / 背景框的 `NodeTextItem`，`QGraphicsTextItem`）不产生
  `QLineEdit` 焦点（`focusWidget()` 是画布视图）→ 改前空格在就地编辑标题时也被吃（无法输入空格）。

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

结论口径：中键是 3D/CAD/EDA/游戏引擎侧默认，空格+左键是图形软件与 Web 画布侧默认，成熟工具多数两条都给；
中键在纯 2D 语境没有别的职务，直接给平移；滚轮缩放属于 Godot/Krita/Blender/KiCad 一派，本仓沿用。
右键平移（Godot 2D / KiCad / Altium / Unity 2D）与本仓右键菜单冲突，不做。

## 3. 落地决定（详见 ADR-0175）

- `StudioViewer.mousePressEvent` 在 `super()` 之前接走中键（`ALT_state` 为真时放行，保留 Alt+中键缩放），
  置 `MMB_state=True` 并记 `_previous_pos`，库自己的 `mouseMoveEvent` 平移 → 节点 / 节点旁命中区 /
  端口 / 面板上一律可平移，且中键不再到场景（端口不误起拖线）。
- 应用级过滤器保留（不能改回 QAction 快捷键：`QLineEdit` 不会对空格做 ShortcutOverride）：
  空格 `KeyPress` 装填、`KeyRelease` 卸下，忽略自动重复；文本 / 数值输入、按钮、下拉、弹窗 / 菜单层、
  场景标题就地编辑（`StudioViewer.is_editing_text()`）时放行；窗口失活 / 应用状态变化卸下。
- 装填状态下 `StudioViewer` 左键按下不调 `super()` → 不选中、不拖节点、不起橡皮筋、不入撤销栈；
  只走 `_set_viewer_pan`（内容跟手）。松开空格不打断进行中的拖动（等左键松开）。
- 光标：装填 OpenHand → 拖动 ClosedHand → 松开还原；中键拖动同样 ClosedHand。
- 「自动」改绑 F5（`actions.py` 的 ActionDef shortcut，QAction 快捷键；工具栏按钮保留）。
  ADR-0027 的「自动模式绑空格键」一条即时被 ADR-0175 修订，其余仍有效。

## 4. 验证

- 回归用例 `tests/test_canvas_navigation.py`（20 条，`@pytest.mark.decision("175")`）：中键在空白 / 节点体 /
  节点外 10 px 命中区平移且不动节点、不改选中、不入撤销栈；中键按端口不起 live pipe；Alt+中键仍走库的
  缩放路径；空格装填后左键拖动只平移；光标循环；松空格不打断拖动；空白处空格拖动不起橡皮筋；过滤器
  装填 / 卸下、自动重复不翻转、文本 / 按钮 / 标题编辑放行、窗口失活卸下；`auto_action` 快捷键 F5 且
  空格不再切换自动；MainWindow 内节点上方中键拖动平移；空格 / 中键「迅速再按」双击后仍能继续拖动。
- 反证：`git stash push -- studio_viewer.py ui.py actions.py` 后同文件全红，`stash pop` 后全绿；
  补丁另以 `git stash push -- studio_viewer.py` 单独反证两条双击用例。
- `uv run pytest -q`：406 passed（基线 386 + 20）。

### 4.1 补丁：双击窗口内再按拖不动（2026-12-29 用户实测）

按住空格不松，左键拖动 → 松开 → 迅速再按 → 再拖不动。根因：Windows 对双按窗口内的第二次按下发
`WM_LBUTTONDBLCLK` 而不发 `WM_LBUTTONDOWN`，Qt 只投递 `MouseButtonDblClick`（不伴随 `MouseButtonPress`）；
原实现只覆盖 `mousePressEvent`，`_space_panning` 未置位。修法：`_starts_pan` / `_begin_pan` 抽出，
`mouseDoubleClickEvent` 在接管态（中键未按 Alt / 空格装填态左键）同款接管，否则交父类（普通双击改名不变）。
中键双击同理。探针：改前 `dblclick 后 space_panning=False、再拖 0`；改后 `True、(-60.37,-30.18)`。

用例侧注意：`sendEvent` 投递的 DblClick 之后没有窗口系统隐式抓取，`QTest.mouseMove` 会被路由到活动窗口
而不是本视图（同进程存在 MainWindow 时实测收不到）→ 这几步移动 / 松手也用 `sendEvent`（`_send_mouse`）。

## 5. 未做 / 后续

- 触控板双指滚动目前仍走 `wheelEvent` → 缩放（`docs/research/touch-input-feasibility.md` §4.2 已记为口径），
  本轮不改，另议。
- 触屏 Phase 1（`TouchNodeViewer` 双指平移 / 捏合缩放、长按右键）仍未做，输入模型表见该文档 §1。
- 中键按在嵌入式面板控件（数值框等）上现在被拦截为平移，不再下发到控件 —— 与「空格=手」同属主流语义。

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
