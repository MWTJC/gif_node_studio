# 节点库拖动添加可行性调研（2026-12-29）

> 触发：左侧节点库（62 个节点 + 背景框 = 63 条按钮）目前只有「点击按钮 → 视口中心新建」一种添加方式。
> 本调研回答：在现有框架（NodeGraphQt 0.6.44 / PySide6 6.11）下，能不能做成「从节点库把节点拖到画布落点添加」。
>
> 决议（2026-12-29）：背景框拖动 = 默认尺寸、落位 = 节点中心对齐指针；已落地为 ADR-0176。
>
> 结论先行：**可行，不需要改执行 / 存档 / 渲染链路，也不引新依赖。** NodeGraphQt 本身带有整条拖放
> 建节点通道（`NodeViewer` 已 `setAcceptDrops(True)`，`dropEvent` → `data_dropped` →
> `NodeGraph._on_node_data_dropped` → `create_node(node_id, pos=(x, y))`），只是本项目用自建按钮
> 代替了库的节点面板而没有接它；离屏探针对本仓 `MainWindow` 实测该通道可直接建出本项目节点、落点
> 坐标准确、面板绑定正常、单条撤销。要补的只有三处：拖拽源（`LibraryButton` 起手）、自定义 MIME 的
> drop 接收（`StudioViewer` 覆盖）、带坐标的创建漏斗（`MainWindow.create_node_at`）。属小改
> （1 条新 ADR + 约 3 个文件 + 测试）。唯一不能离屏验证的是真手势（Windows 原生拖放循环），
> 实机清单见 §6。

## 1. 现状（代码核实）

| 项 | 现状 | 出处 |
|---|---|---|
| 添加交互 | 节点库按钮 `clicked` → `MainWindow.create_node(kind)`：在**视口中心**建节点 + 节点尺寸 ±10% 随机抖动 | `ui/ui.py:715`、`ui/ui.py:1122-1148` |
| 节点库 | 280px 固定宽 `QDockWidget`，可折叠分类 + 过滤框，单列 `LibraryButton`（`QPushButton` 子类，左图标右标题） | `ui/ui.py:665-756`、`ui/widgets.py:76-113` |
| 画布视图 | `StudioViewer(NodeViewer)`，经 `NodeGraph(viewer=...)` 官方扩展点注入；现只覆盖建线校验两个方法 | `ui/ui.py:437-439`、`ui/studio_viewer.py:47-76` |
| 背景框 | 单独按钮走 `create_backdrop()`：有选中节点则包裹它们，否则视口中心默认尺寸 | `ui/ui.py:1151-1184` |
| 库内拖放 | 未接任何拖放通道；`LibraryButton` 无拖动起手逻辑 | — |

## 2. 框架侧事实

### 2.1 NodeGraphQt 0.6.44 自带拖放建节点通道（代码核实）

链路：`NodeViewer.setAcceptDrops(True)`（`NodeGraphQt/widgets/viewer.py:72`）→
`dragEnterEvent` / `dragMoveEvent` 只接受 `nodegraphqt/nodes`、`text/plain`、`text/uri-list`
三种 MIME，其余 `ignore()`（`viewer.py:681-696`）→ `dropEvent` 把落点 `mapToScene` 后发
`data_dropped(mimeData, QPoint)`（`viewer.py:674-679`，信号声明 `viewer.py:53`）→
`NodeGraph._on_node_data_dropped`（`NodeGraphQt/base/graph.py:338-394`）：

- `nodegraphqt/nodes` 负载为 URN `nodegraphqt::node:<type_id>`（`constants.py:17-19`；库自带
  `NodesPaletteWidget` 的 `mimeData()` 就是这么填的，`custom_widgets/nodes_palette.py:124-132`；
  其网格视图 `DragOnly`，`nodes_palette.py:143`；类文档写明 "a user can create nodes by dragging
  and dropping"，`nodes_palette.py:169`）。处理器按 `node:([\w\.]+)` 解析（可多个，`;` 连接，
  后续各 +80），逐个 `self.create_node(node_id, pos=(x, y))`（`graph.py:352-362`）。
- `text/uri-list` 已被「文件拖入 → `import_session(local_file)`」占用（`graph.py:363-392`）：
  自定义节点 MIME 不能借用这两种格式，否则会抢走文件导入 / 文本拖放。

库的 `NodeGraph.create_node(node_type, ..., pos=None, push_undo=True)`（`graph.py:1189-1297`）
把 `pos` 写进模型后才构造 `NodeAddedCmd`（`graph.py:1272-1276`、`1280-1288`），所以
「带落点的一次创建」天然是**一条撤销记录**。

`StudioViewer` 目前**没有**覆盖 `dragEnterEvent` / `dragMoveEvent` / `dropEvent`（探针实测），
拖放行为完全是库默认值。

### 2.2 离屏探针实测（本仓 `MainWindow`，`QT_QPA_PLATFORM=offscreen`）

探针：会话 scratch 脚本，起 `MainWindow`（临时 `workspace` / `settings.ini`）后直接调
`graph` / `viewer` 的库方法（未入仓，复跑方式见本节末）。结果：

| 项 | 实测 |
|---|---|
| `graph.viewer()` 类型 / `acceptDrops()` | `StudioViewer` / `True` |
| `StudioViewer` 是否覆盖 `dropEvent` / `dragEnterEvent` | 否 / 否 |
| `dragEnterEvent` 对 `nodegraphqt/nodes` | 接受（`accepted=True`） |
| `dragEnterEvent` 对自定义 MIME `application/x-gif-node-studio.node-kind` | 拒绝（`accepted=False`）→ 想用自己的 MIME 必须覆盖 `StudioViewer` |
| `graph._on_node_data_dropped(mime, QPoint(321, 123))` | 新建 1 个 `anime_gif.VideoInputNode`（名 `视频输入`），`x_pos=321.0, y_pos=123.0`（落点 = 节点**左上角**），视图尺寸 `274.0×368.25` |
| 同上：应用侧绑定 | `node.id in win.panels` 为 `True`（`node_created` → `_on_node_created` → `_bind_node` 生效）；`selected=True` |
| 同上：撤销 | `undo_stack().count()` +1；一次 `undo()` 后节点消失 |
| `graph.create_node(type_id, pos=(50, 60))` | `x_pos=50.0, y_pos=60.0`；一次 `undo()` 即删（单条） |
| `MainWindow.create_node(kind)` | 落在视口中心附近（实测 `298.64, 211.22`），只支持「中心 + 抖动」 |

`type_id` 与本仓注册一致：`f"{cls.__identifier__}.{cls.__name__}"`，例 `anime_gif.VideoInputNode`；
`cls = node_class_by_kind(kind)`。

探针形状（复跑要点）：`QT_QPA_PLATFORM=offscreen PYTHONPATH=src uv run python <probe.py>`；
构造 `MainWindow(workspace=tmp/"cache", settings=SettingsManager(tmp/"settings.ini"))`；别调
`win.close()`（画布已有新建节点 → `closeEvent` 的「未保存」确认框会挂死离屏进程），末尾
`sys.stdout.flush(); os._exit(0)`。

### 2.3 缺口（要补的三处）

1. **拖拽源**：`LibraryButton`（`QPushButton`）按住移动时不会自己起拖。按下时记坐标，移动超过
   `QApplication.startDragDistance()`（Qt 文档：按住后移动多少像素才被解释为拖动）后构造
   `QDrag` 并 `exec()`。普通单击仍走现有 `clicked`。
2. **drop 接收**：原生通道只认库的三种 MIME。若用自定义 MIME（为了可控落位与背景框语义），
   必须在 `StudioViewer` 覆盖 `dragEnterEvent` / `dragMoveEvent` / `dropEvent`——
   `StudioViewer` 已是官方扩展点，与现有 `connection_rejected` 信号同一形态。
3. **带坐标的创建漏斗**：`MainWindow.create_node` 没有坐标入参；且原生通道走
   `NodeGraph.create_node`，不发 `node_selected` → 帮助面板的 `_selected_node` 不刷新；
   背景框「包裹选中」的语义也不适用于拖放。抽一个 `create_node_at(kind, scene_pos)` 统一承接。

## 3. 同类产品先例（已交付产品，官方文档原文）

| 产品 | 入口 | 官方文档说法 |
|---|---|---|
| ComfyUI | 左侧 Node Library | "Drag a tile onto the canvas to add the node to your workflow." |
| Substance 3D Designer | Library 面板 | "To use an asset from the library, drag and drop it to the desired location."（Ctrl 多选可整批拖入图） |
| Node-RED | 左侧 Palette | "Nodes can be added to the workspace by either: dragging them from the palette, using the quick-add dialog, or importing from the library or clipboard."（拖放与快捷添加并存） |
| Unreal Blueprint | MyBlueprint 面板 | "The first method uses a Drag-and-drop procedure where you add nodes to your graph by dragging and dropping nodes from the MyBlueprint window onto your graph."（另有右键菜单、从引脚拖出） |
| Qt Widgets Designer | Widget Box | "Objects are added to the form by dragging them from the main widget box and dropping them in the desired location on the form." |
| NodeGraphQt（库自带） | `NodesPaletteWidget` | 类文档："a user can create nodes by dragging and dropping" |
| Nuke / TouchDesigner | Tab 菜单（无侧栏库） | 见[节点库检索调研](node-library-search.md) §2——没有侧栏库的编辑器自然没有库拖放入口 |

**机制聚类**：拖放添加总是挂在「侧栏 / 面板式节点库」上（Node-RED、ComfyUI、Substance、
Unreal MyBlueprint、Qt Designer），并且与「点击 / 快捷搜索添加」并存而不是取代。Nuke、
TouchDesigner 这类只有 Tab 菜单的编辑器没有这条入口——说明它不是节点编辑器的必备项，而是
侧栏库形态的常见搭配；本项目已有侧栏库，接上它属于补齐形态短板。

### 我们 / 主流 / 差距

| 维度 | 我们（现状） | 主流 | 差距 |
|---|---|---|---|
| 侧栏库点击添加 | 有（视口中心 + 抖动） | 都有 | 无 |
| 侧栏库拖放添加 | 无 | Node-RED / ComfyUI / Substance / Unreal / Qt Designer | 缺 |
| 框架支持 | NodeGraphQt 自带整条拖放通道 + 拖放面板组件 | — | **已具备，未接入** |
| 落点定位 | 无（固定视口中心） | 拖放按落点 | 缺 |
| 多选整批拖入 | 不适用（单选按钮列表） | Substance（Ctrl 多选）、NodeGraphQt palette | 可选后续 |

## 4. 路线与代价

| 路线 | 做法 | 改动面 | 落位可控 | 代价 / 风险 | 判决 |
|---|---|---|---|---|---|
| A. 复用库原生 MIME | 拖拽源发 `nodegraphqt/nodes`，负载 `nodegraphqt::node:<type_id>`，库自己 `create_node(node_id, pos=落点)` | 只动 `LibraryButton` | 落点 = 节点**左上角**，不能居中 / 偏移 | 背景框会走库 `create_node` 而非 `create_backdrop`；帮助面板不刷新 | 可作 spike 验证，不采纳为最终形态 |
| B. 自定义 MIME + `StudioViewer` 覆盖 + 漏斗（推荐） | `LibraryButton` 发自定义 MIME；`StudioViewer` 接 drop 发 `node_dropped(kind, scene_pos)`；`MainWindow.create_node_at` 落位 | `widgets.py`、`studio_viewer.py`、`ui.py` 三处 + 测试 | 全部可控（居中 / 标题落点 / 背景框语义） | 约 40–60 行新代码；需先立 ADR（用例要挂 `@pytest.mark.decision`） | **采纳** |
| C. 不用 QDrag，自画 ghost 跟手 | 按钮按下后显示半透明预览随鼠标移动，松手命中画布则建 | 自写状态机 | 可控 | 取消、光标、跨控件命中、拖出窗口全要自写；无系统拖放反馈 | 不推荐 |
| D. 换用库自带 `NodesPaletteWidget` | 它原生支持拖放 | 替换整个节点库面板 | 库决定 | 2 列方形网格、无分类折叠 / 过滤 / hover 帮助（网格形态本项目已回退过，`ui/widgets.py:79-83`） | 不采纳；只借它的 MIME 约定 |

## 5. 推荐方案（路线 B）落地契约

- **MIME**：`application/x-gif-node-studio.node-kind`，负载 `kind`（UTF-8）。不碰 `text/plain` /
  `text/uri-list`（后者是文件拖入导入会话的既有通道）。
- **拖拽源（`LibraryButton`）**：`mousePressEvent` 记按下点；`mouseMoveEvent` 中左键且超过
  `QApplication.startDragDistance()` → 构造 `QDrag`（`QMimeData` + 小 pixmap + hotspot），
  `exec(Qt.CopyAction)`；`mouseReleaseEvent` 若已起拖则不调 `super()` 并 `setDown(False)`，
  防止拖完误发 `clicked` 再建一个；未起拖的单击仍走现有 `clicked`。
- **画布接收（`StudioViewer`）**：`dragEnterEvent` / `dragMoveEvent` 只认自定义 MIME（其他格式
  回落 `super()`，保留库三种格式的原行为，不破坏文件拖入导入）；`dropEvent` 里
  `event.position().toPoint()`（Qt6；`mapToScene` 收视口坐标）→ `mapToScene` → 发
  `node_dropped(kind, scene_pos)`，不直接建节点（Viewer 不碰应用层，与 `connection_rejected` 同款）。
- **创建（`MainWindow`）**：`create_node_at(kind, scene_pos)` 复用现有 `create_node` 主体（节点类
  解析、`graph.create_node`、`push_undo=False` 定位、帮助刷新），去掉随机抖动、接受坐标；落位
  建议「节点中心落在落点」：`bounds = node.view.boundingRect()`，
  `pos = (scene_pos.x() - bounds.width()/2, scene_pos.y() - bounds.height()/2)`（也可选
  「指针落在标题栏」）。探针已验 `push_undo=False` 定位与 `create_node(pos=...)` 两种写法都是单条撤销。
- **背景框**：一期建议「拖动 = 默认尺寸框落在落点」，不走 `create_backdrop` 的「包裹选中」
  分支（那是点击按钮的语义）；或一期不做背景框拖动。需在 ADR 里写死。
- **运行中**：与点击一致（`create_node` 无 busy 守卫）；落点在画布外或按 Esc → 由 Qt 拖放循环
  取消，不建节点。

**测试口径**：

- 可离屏测：`dropEvent` / `node_dropped` 直接喂合成 `QDropEvent` / 信号，断言节点类型、落点 →
  坐标（含居中偏移）、单条撤销、面板绑定、帮助面板刷新；`LibraryButton` 状态机用桩（monkeypatch
  `QDrag.exec`）断言「起拖后 `clicked` 不触发、单击仍触发」。新增用例须挂
  `@pytest.mark.decision("N")`（ADR-0150），所以先立 ADR（下一个编号 0176）再动码。
- 不能离屏测：真实 `QDrag` 手势（平台拖放循环、光标、Esc / 跨出窗口取消）——见 §6 实机清单。

## 6. 需要实机确认的最小清单（离屏测不出，须在桌面版点一遍）

1. 按住库按钮拖到画布松手 → 落点出现节点，节点中心（或标题）与指针一致；默认缩放与放大 / 缩小各试一次。
2. 单击库按钮仍只建一个节点、位置仍在视口中心；按住拖出再拖回按钮松手 → 不新建、不误触发。
3. 拖到画布外（工具栏 / 右侧帮助面板 / 窗口外）松手 → 无节点、无报错。
4. 拖拽途中按 Esc → 取消，无节点。
5. 拖到已有节点 / 端口上松手 → 照常落在该点，不受节点身份影响。
6. 节点运行中（进度条走）拖放 → 与点击一致（允许）。
7. 拖「背景框」按钮 → 按定稿语义（落点默认尺寸框）。
8. 高 DPI（本机 1.75）下落点无半格 / 整格偏移。

## 7. 来源

- NodeGraphQt 0.6.44 源码（本机 `.venv/Lib/site-packages/NodeGraphQt`）：
  `widgets/viewer.py`（53、72、674-696）、`base/graph.py`（108、225、338-394、1189-1297、
  1272-1288）、`custom_widgets/nodes_palette.py`（124-143、169）、`constants.py:17-19`
- ComfyUI Node Library：<https://docs.comfy.org/interface/node-library>
- Substance 3D Designer Library：<https://experienceleague.adobe.com/en/docs/substance-3d-designer/using/workspace/library/the-library>
- Node-RED Workspace → Nodes：<https://nodered.org/docs/user-guide/editor/workspace/nodes>
- Unreal Engine Placing Nodes：<https://dev.epicgames.com/documentation/en-us/unreal-engine/placing-nodes-in-unreal-engine>
- Qt Widgets Designer Widget Editing Mode：<https://doc.qt.io/qt-6/designer-widget-mode.html>
- Qt Drag and Drop 总览：<https://doc.qt.io/qt-6/dnd.html>（`setAcceptDrops` + `dragEnterEvent` /
  `dropEvent`；`startDragDistance` 含义）、QDrag 类：<https://doc.qt.io/qt-6/qdrag.html>
- 本项目前期调研：[节点库检索调研](node-library-search.md)（侧栏库先例与过滤 / 折叠）
