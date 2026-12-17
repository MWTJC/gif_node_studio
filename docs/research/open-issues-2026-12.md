# 开放问题调研记录：交互打磨、打包裁剪与方案资源化（2026-12-17）

> 来源：仓库根 `发现的问题.txt`（7 条）。本轮**只做记录与调研，不改代码**。
>
> 证据口径（均为本轮实取，不靠推测）：
>
> - 源码/库源码行号（`src/gif_node_studio/...`、`.venv/Lib/site-packages/NodeGraphQt/...`、`qtawesome/...`、`PIL/...`、`nuitka/...`）；
> - 离屏探针：用生产同一构造路径（`MainWindow(workspace=tmp, settings=SettingsManager(tmp))` + `QT_QPA_PLATFORM=offscreen`）复现行为，探针脚本在 scratch（未入库）；
> - 编译产物分析：对 `dist/gif_node_studio.dist` 做 PE 导入表解析 + 运行 `gif_node_studio.exe --test` 时轮询 `EnumProcessModules` 收集实际加载模块；
> - 联网资料：Microsoft Learn 官方文档与 Nuitka 手册/插件源码。
>
> ⚠️ 产物时效：工作区里的 `dist/gif_node_studio.dist` 是 **2026-08-22 19:42** 的构建（比源码旧：缺 `runtime/gifski/`，`node_presets/` 只有 3/6 份，无 通用录屏转gif/录屏转gif/T_FAM）。第 5、6 条的体积/加载数字以这份产物为准，重建后会有小幅出入（结论不变）。

---

## 1. 非法连接能否交由 graph 层管理；屏蔽而不切断原有合法连接；提示改走状态栏

### 结论

**能，而且现成的扩展点在库的 viewer 层。** 推荐做法：给 `NodeGraph` 注入一个 `NodeViewer` 子类，在**建线之前**按端口类型拒绝（拖拽悬停即变紫、松手直接不建），并把拒绝原因改走状态栏；删掉现在「建完再拆 + 弹模态框」的事后校验。不要用库自带的 `accept_connection_types` 白名单字典（理由见对比）。

### 现状与证据

- 现在的事后校验：`ui/ui.py:1598 _on_port_connected`——连接建立后才 `disconnect_from(push_undo=False, emit_signal=False)`，然后 `QtWidgets.QMessageBox.warning(self, "非法连接", mismatch)`（阻塞弹窗）。
- 类型判定唯一来源：`_connection_type_mismatch`（`ui/ui.py:139`）用 `_port_type_of`（`ui.py:116`）查 `StudioNode.definition` 的 `PortDefinition.type`（只有 `MANIFEST` / `SEQUENCE`）。
- **为什么「原有合法连接会被断开」**：`Port.connect_to` 对「非 multi_connection 且已有连线的输入端口」会**先 push 断开命令**再 push 连接命令（`NodeGraphQt/base/port.py:288-317`）。于是「连错一次」的时序是：旧合法线被断开 → 非法线建立 → `_on_port_connected` 把非法线拆掉 → 端口上两条都没有。离屏探针实测（`空白序列.序列图片 → 灰度化.序列图片` 合法；再用 `视频输入.格式化清单 → 灰度化.序列图片` 连同一个输入端口）：

  | 观察点 | 结果 |
  |---|---|
  | 弹窗 | 命中一次 `QMessageBox.warning("非法连接", "非法连接：格式化清单 -> 序列图片")` |
  | 连错后目标端口连线 | `[]`（旧合法线也没了） |
  | 撤销栈 | 2 条 `connect port`（断旧 + 建错，均入栈） |
  | 撤销 1 次 | 旧合法连接回来（碰巧因为宏里含断开命令） |

- 附带小 defect：`_connection_type_mismatch` 的格式化串 `"非法连接：{out_name} -> {in_name}"` 没有 `expected/actual/source/target` 占位，`_port_type_label` 成了死代码，提示里既无节点名也无类型名——改状态栏时顺手把文案补齐（见下）。
- 库在拖拽路径上的原生拦截点（`NodeGraphQt/widgets/viewer.py`）：
  - `_validate_accept_connection`（:915）/ `_validate_reject_connection`（:965）；
  - hover 时调用（`sceneMouseMoveEvent` :794）→ 不接受则指针色 `[150,60,255]`（紫）；
  - 松手时调用（`apply_live_connection` :1048-1078）→ 命中 `restore_connection` 分支：**只 `end_live_connection()` 后 return，不发 `connection_changed`** → 不建新线、不断旧线、不入撤销栈（把已存在的 `_detached_port` 复原）。
  - 这两处读的是 `self.accept_connection_types` / `reject_connection_types`，即 `model` 上按 `(node_type, port_type, port_name, accept_ntype, accept_ptype, accept_pname)` 精确枚举的白名单/黑名单（`base/model.py:522`、`graph.py:170-174`），并在 `_serialize` 时**整表 `json.dumps` 写进每份存档的 `graph` 段**（`graph.py:1749`；现有预设里是 `"accept_connection_types": "{}"`）。
- `NodeGraph(viewer=..., undo_stack=...)` 是官方扩展点：`graph.py:132-151` 用 `kwargs` 覆盖 `model / node_factory / undo_stack / viewer`。

### 方案对比

| 方案 | 做法 | 代价 / 风险 | 评价 |
|---|---|---|---|
| **A（推荐）viewer 子类** | `class StudioViewer(NodeViewer)`：① override `_validate_accept_connection`，把 `from_port`/`to_port`（`PortItem`，有 `.node.id`、`.name`、`.port_type`）映射回 `StudioNode.definition` 做 PortType 判定（复用 `_connection_type_mismatch` 的规则，建议下沉为 `nodes/` 里的纯函数）；② override `apply_live_connection`：先做同一判定，拒绝时 `emit` 自定义信号 `connection_rejected(QtCore.Signal(str))` + `end_live_connection()`，不走 `super()`。UI 接该信号 → `statusBar().showMessage(text, 3000)` | 需把 `MainWindow` 里的 `NodeGraph()` 换成 `NodeGraph(undo_stack=stack, viewer=StudioViewer(undo_stack=stack))`（两处要共用同一个 `QUndoStack`）；hover 每帧调用 `_validate_accept_connection`，**信号只能在 drop 时发**（否则刷屏）；不覆盖程序化建线路径（见下） | 规则仍只有「definition 的 PortType」一个事实源；拦截在建线之前，旧线保住、无撤销脏记录 |
| B 原生 `accept_connection_types` 白名单 | 启动时按 `NODE_CLASSES` 枚举所有 (节点类, 端口) × 可接受对端 | 60 个节点 × 各端口 × 对端类型与端口名 → 几千条；**每次 `save_session_clean` 都会把它整表写进方案 JSON**（`graph.py:1749`），存档体积和 diff 噪声不可接受；且是一份与 definition 平行、升级节点必忘更新的表 | 不采用 |
| C 维持事后拆线 | 现状 | 用户已报的「断原有合法连接」；且撤销栈留下错线命令 | 不采用（仅作为程序化路径的兜底日志） |

### 实施要点（下一轮做之前要验的）

1. **程序化路径不经 viewer**：`_deserialize` 建线（粘贴/克隆/读档/导入）只查「输入端口是否已占」（`graph.py:1863-1877`），`Port.connect_to` 也不看 PortType。目前应用内除了 viewer 拖拽没有别的 connect 调用（已 grep `connect_to(`：只有 `ui.py:1603` 是断开）。建议把判定抽成纯函数后在三处共用：① `StudioViewer`（拖拽）；② `sanitize_session_data`（读档/导入时剔除存档里非法连线并写进 `SessionLoadReport`）；③ 保留 `graph.port_connected` 上一个只记 `logger.warning`、不弹窗不拆线的观察者当遥测。
2. 拒绝文案建议：`非法连接：<源节点>.<输出端口>（格式化清单）→ <目标节点>.<输入端口>（序列图片）`，状态栏 3 秒（用 `showMessage(msg, 3000)`，不要用无 timeout 的常驻消息挤掉「已保存」类反馈）。
3. `PortItem` 上能拿到的是 `node.id / name / port_type`（graphics 层），映射回 `NODE_CLASSES` 的 `definition` 可用 `registry._definitions_by_class()` 或给 `registry` 加 `definition_by_type(type_)`——注意别在 hover 热路径上实例化节点。
4. 验收：连错后目标端口原有连线仍在、`undo_stack().count()` 不变、无 modal（只用状态栏）、悬停时指针变紫；补测试（`tests/` 现有 offscreen graph fixture 可以直接调 `viewer.apply_live_connection` 模拟松手，或 QTest 拖拽）。

---

## 2. 导入预设后把导入的节点全部设为当前选中

### 结论

**可行且便宜**：导入后把「导入前 id 集合之外的新节点」用 **view 级选中**（`node.view.setSelected(True)`）设为选中；务必先清掉旧选中。不要用 `node.set_selected(True)`（会往撤销栈塞 `property "X:selected"` 命令，实测每节点 1 条）。

### 现状与证据

- `import_preset_file`（`ui/ui.py:2199-2253`）走 `deserialize_session(data, clear_session=False, clear_undo_stack=True)`；`deserialize_session` 末尾无条件 `self.clear_selection()`（`graph.py:1938`）→ 导入完所有节点都未选。
- 离屏探针（画布先放一个 `空白序列`，再 `import_preset_file(序列GIF化.json)`）：导入后 `selected_nodes() == []`；新节点坐标取自存档绝对坐标（如 (569,219)、(1017,273)、(1383,290)…），与原有节点直接叠在同一区域。
- 选中状态还会被别处带进来：`graph.create_node` 默认 `selected=True`（`graph.py:1189`，探针里最后新建的 `GIF 输入` 是 selected）；点击背景框会连带把框内**全部节点**选中（`qgraphics/node_backdrop.py:146-158`）；ADR-0108 里记过「`connect_to` 会选中目标节点」。所以「用户刚导入完，画布上却零散选着几个」很常见，与第 4 条叠加。

### 方案与实测依据

- `node.set_selected(True)` → `set_property('selected', True)` → 推 `PropertyChangedCmd`：探针实测选 2 个节点后撤销栈多 2 条 `property "…:selected"`；`graph.clear_selection()` 也一样（1 条宏 `clear selection`，`graph.py:1611-1617`）。这些都会改变 (count, index)，按 ADR-0085 会把方案标脏。
- `node.view.setSelected(True/False)`：探针实测 `graph.selected_nodes()` 立即反映、撤销栈 **0 新增**（`graph.selected_nodes()` 读的是 `viewer.selected_nodes()`，`graph.py:1566`）。清选同理：`for n in graph.all_nodes(): n.view.setSelected(False)`。
- 落地形态（下一轮）：
  ```
  before_ids = {n.id for n in self.graph.all_nodes()}
  ... deserialize + 绑定循环（现有代码已按「node.id not in self.panels」识别新增）...
  new_nodes = [n for n in self.graph.all_nodes() if n.id not in before_ids]
  for n in self.graph.all_nodes(): n.view.setSelected(False)   # 清旧选（含旧节点、含被背景框连带选中的）
  for n in new_nodes: n.view.setSelected(True)
  ```
- 顺带：选中后用户一次拖动就是多选整体移动（NodeGraphQt 原生多选拖拽）；也可以提示「按 Ctrl+Shift+L 智能布局」。是否要把导入节点挪到可视区中心/让出位置属另一个体验问题（可留待「旧新混排」单独设计，如按包围盒右侧偏移粘贴），本次不展开。

### 验收

导入后 `selected_nodes()` 恰为新节点集合、旧节点不被选、撤销栈无新增选中命令；`test_startup_splash.py`（ADR-0089 的探针测试）里对导入的断言补上选中项。

---

## 3. 导入预设没有进撤销栈，导入不可撤销

### 结论

**现状确实不可撤销，而且更糟：导入会把导入之前的所有撤销历史一起清掉。** 根因是 `deserialize_session(..., clear_undo_stack=True)` + `_deserialize` 建节点根本不走撤销栈。可行路径有两条，推荐「逐节点可撤销重放」（A）；「快照式整图 undo 命令」（B）实现简单但重放代价大、对已有画布不友好。

### 现状与证据

- `import_preset_file`：`deserialize_session(data, clear_session=False, clear_undo_stack=True)`（`ui.py:2222`），注释也写明「deserialize_session 末尾清空撤销栈（count/index 归零），不置 None 会误判干净（ADR-0085）」——是明知而为的临时处理。
- `deserialize_session`（`graph.py:1920-1940`）：`_deserialize` → `clear_selection()` → `if clear_undo_stack: self._undo_stack.clear()`。
- `_deserialize` 内部：节点用 `node_factory.create_node_instance` + `model.set_property` + `self.add_node(...)` 直接落图（`graph.py:1838-1860`），**不产生撤销命令**；只有连线用 `self._undo_stack.push(PortConnectedCmd(in_port, out_port, emit_signal=False))`（:1872）——而这条命令引用的节点无法被撤销删除。
- 探针实测：导入前撤销栈 `count=1 ['create node: "空白序列"']` → 导入后 `count=0, canUndo=False`，`st.undo()` 无效，7 个节点不动。
- 因此「只把 `clear_undo_stack` 改成 False」不行：会得到「撤销能撤连线、撤不掉节点」的半截历史，比现在更坏。
- 库内先例：`paste_nodes` 也把 `clear_selection() + _deserialize(relative_pos=True) + set_selected` 包在 `beginMacro('pasted nodes')` 里（`graph.py:2087-2114`），但同样只有连线入栈——库并没有「可撤销的反序列化」。

### 方案对比

| 方案 | 做法 | 成本 | 主要风险 |
|---|---|---|---|
| **A（推荐）逐节点可撤销重放** | `graph.begin_undo("导入预设")` 宏内：对清洗后的 session 数据逐节点 `graph.create_node(type_, name=..., selected=False, pos=...)`（`push_undo=True` → `NodeAddedCmd`，undo 删节点并发 `nodes_deleted`，UI 的 `_on_nodes_deleted` 已就位；redo 发 `node_created` → `_on_node_created` 自动 `_bind_node`）；`set_property` 恢复 `custom` 参数与背景框 `width/height`（各自入栈、同属宏）；连线用 `out_port.connect_to(in_port)`（`PortConnectedCmd`）。最后选中新节点（用第 2 条的 view 级选中，避免额外命令） | 中：需复刻 `_deserialize` 用到的语义子集（参数/名称/位置/背景框/`port_deletion_allowed`/`subgraph_session`，后者本项目未用）；代码量约 80-120 行 + 测试 | ① `PropertyChangedCmd.redo` 只写模型不回调 `panel.set_values`（[已知限制](../limitations.md)第 19 条）→ 导入后仍需像现在一样对每个新节点 `panel.set_values(node.params)`（实施期第一个要验的点）；② 节点 id 由库重新生成（存档里是旧 uuid，连线靠运行期映射，别按 id 引用）；③ 撤销后重做，节点运行时产物（`output_data/preview`）已清 → 应保持「新节点 dirty」语义；④ 节点创建顺序 / 背景框与成员关系按存档 |
| B 快照式自定义 `QUndoCommand` | push 一条命令，存 before/after 全图 `serialize_session()`；undo/redo = `clear_session` + 反序列化 + 重建面板 | 小（~50-80 行），不动库语义 | 每次 undo/redo 销毁重建**全部**节点对象：面板、预览、运行产物、选中、帮助面板全重置；与已有撤销历史混用后按一次 Ctrl+Z 就是全画布重建（用户观感差、代价随画布规模线性增长） |
| C 现状 | 不动 | 0 | 导入不可撤销 + 抹掉旧历史 |

### 与方案 A 的联动

- ADR-0085（dirty 由撤销栈 `(count,index)` 派生）：A 落地后导入天然入栈 → (count,index) 偏离 `_clean_undo_pos` → 自动脏；撤销回到导入前若 (count,index) 恰等于 clean 位置还能自动回到干净（比现在「导入后必须保存才干净」更准确）。`self._clean_undo_pos = None`（`ui.py:2249`）那一行即可删掉/或保留无害。
- 冲突场景提醒：`deserialize_session` 末尾的 `clear_selection()` 会往栈里压命令再 clear（在 clear_undo_stack=True 时被清掉）；A 不走 `deserialize_session`，没有这个问题，但要自己负责「导入后 selection」。

### 验收

先建 1 个节点 → 导入 N 节点 → 宏条目 +1（文本「导入预设」）且旧 `create node` 历史仍在；`undo()` 一次：节点集合/连线/位置精确回到导入前，`(count,index)` 回到原值（dirty 恢复干净）；`redo()` 一次：内容回来、新节点全部 dirty 且面板值正确；现有导入测试同步更新。

---

## 4. 自动布局因当前选中节点出现「异常行为」

### 结论

**不是布局算法出错，而是作用域被选中状态左右**：`layout_graph_smart` 在「选中 ≥2 项」时只布局选中集（ADR-0108 起的有意设计「局部整理」），其余节点原地不动，于是新旧节点/背景框叠在一起，看起来就是「异常」。**采纳用户建议「布局前先清空全部选择」可行**，但清选必须用不写撤销栈的方式（view 级），并且要同时处理两点：① 现有两条测试明确钉住「选中集作用域」，要一起改；② 两个「上游/下游自动布局」入口同样读选中，语义要统一。

### 现状与证据

- 作用域裁决：`hotkey_functions.py:248-277`：`selected = graph.selected_nodes()`；`len(sel_plain)+len(sel_backs) < 2` → 布局全图；否则选中集 + 背景框闭包（含选中节点的框、嵌套框、全部成员）。
- 同源入口：`layout_graph_up`（`L`）与 `layout_graph_down`（`Ctrl+L`）都是 `nodes = graph.selected_nodes() or graph.all_nodes()`（`hotkey_functions.py:152-165`）；动作定义见 `ui/actions.py:113-115`（另 `Ctrl+Shift+L` 智能布局）。
- 测试钉住行为：`tests/test_layout_smart_ui.py:134 test_smart_layout_scope_selected_only`（「选中 ≥2 → 只动选中集；组外游离节点不动」）、`:151 test_smart_layout_backdrop_closure`。
- 离屏探针（3 个节点：`GIF 输入`、`空白序列 1`、`灰度化`，连接 空白序列 1→灰度化；选中前两者后调 `layout_graph_smart`）：

  | 节点 | 布局前 | 布局后 | 结果 |
  |---|---|---|---|
  | GIF 输入（选中） | (2000, 0) | (0, 0) | 移动 |
  | 空白序列 1（选中） | (0, 500) | (32, 410) | 移动 |
  | 灰度化（未选中） | (300, 500) | (385, 410) | 移动（闭包/边拉入） |
  | 之前导入的 7 个节点（未选） | … | 原坐标不变 | 不动 → 与移动后的选中集叠在一起 |

  （该探针里 ELK 因 stdin 脚本缺 `__main__` 守卫回退到 v2，但作用域裁决与后端无关，v2/ELK 结论相同。）
- 选中从哪来（都不是用户刻意「选中做局部布局」）：新建节点默认 `selected=True`；点背景框会把框内全部节点选中（`node_backdrop.py:146-158`）；`connect_to` 会选中目标节点（ADR-0108 已记录过的坑）。
- 「清选」的代价：`graph.clear_selection()` 会 `beginMacro('clear selection')` + 每节点 `set_property('selected', False)`（`graph.py:1611-1617`）→ 实测撤销栈多 1 条宏；如果放进「智能布局」的 `begin_undo` 里，撤销布局会连带把选中状态回滚，行为混杂。**用 view 级清选**（`n.view.setSelected(False)`，实测不入栈，见第 2 条）即可规避。

### 可选做法

| 做法 | 行为 | 代价 |
|---|---|---|
| **① 按用户建议：入口处 view 级清选，智能布局恒全图** | 任何选中状态下 `Ctrl+Shift+L` 都排全图；不再有隐式局部布局 | 改动极小；删除/改写两条作用域测试；失去「局部整理」能力（可留作待定） |
| ② 显式化（若想保留局部整理） | 把作用域裁决抽成参数：`layout_graph_smart(graph, scope="all"|"selection")`；新动作/快捷键（如 `Ctrl+Shift+K`）走 `selection`；主入口恒 `all`；「上游/下游」两入口一并对齐或同样清选 | 多一点胶水；两条测试改为显式传参 |
| ③ 保留现状 + 状态栏提示 | 局部布局后在状态栏写「仅布局选中的 N 个节点」 | 0 改动，但误解仍在 |

推荐 ①（或 ②，如果舍不得局部整理）；③ 只适合当作过渡。顺带：若选 ①，清选放在读取作用域之前，`layout_graph_smart` 本身就不用再调 `graph.selected_nodes()`（或保留分支但永不走），`layout_graph_up/down` 要么同样先清选，要么明确继续用选中集并在文档写清，避免三个「布局」对选中的敏感度不一致。

### 验收

选中任意数量节点时智能布局结果 == 未选中时；undo 一次回布局前（位置/背景框尺寸，与原 `test_smart_layout_undo_roundtrip` 一致），且撤销栈里只有 `智能布局` 一条宏（不含 selection 命令）。

---

## 5. Nuitka 产物的 DLL 进一步裁剪可行性

### 结论

**能省的很少，可稳定拿到的约 6.6–6.9 MB（≈5.6%，110.3 MB 文件字节 / 106 MB 目录），且必须用 Nuitka 选项在构建期排除，不能事后手删 dist**（standalone 是封闭世界，编译期没注册的模块运行时 `ImportError`，`docs/packaging.md` 已记过 QtSvg 的教训）。真正的大头（`av.libs` 19 MB、`runtime/imagemagick` 11 MB、Qt 主体、qtawesome 字体 6 MB、numpy 5.7 MB）被依赖闭包或库自身行为锁死；想动它们等于换依赖，不在「裁剪 dll」范畴。

产物事实：`dist/gif_node_studio.dist` 214 个文件、110.3 MB 文件字节（8-22 旧构建）；`gif_node_studio.exe` 8.6 MB。

| 类别 | 大小 | 说明 |
|---|---|---|
| `av.libs` | 19 MB | avcodec/avfilter/avformat/avutil + 16 个 codec 静态依赖 DLL |
| `runtime/imagemagick` | 11 MB | minimal 集（13 核心 DLL + 2 coder + thresholds；coder 双份 0.46 MB 为设计兜底，见 packaging.md） |
| Qt 主体 | ≈40 MB | qt6core 10.5 / qt6gui 9.6 / qt6widgets 6.6 / PySide6 9.4 / qt6svg 0.6 … |
| `qtawesome` | 6.0 MB | 12 套图标字体 ttf + charmap json |
| `qt6pdf` | 4.6 MB | 仅由 imageformats/qpdf.dll 引用 |
| `numpy.libs` + `numpy` | 3.8 + 1.9 MB | openblas 被 `_multiarray_umath.pyd` 导入表硬依赖 |
| `PIL` | 3.6 MB | `_avif` 1.8 / `_imaging` 0.8 / `_imagingft` 0.8 / `_webp` 0.18 / `_imagingcms` 0.1 |
| `qt6opengl` + `qt6openglwidgets` + `qt6datavisualization` + 对应 .pyd | ≈3.5 MB | 启动即加载（见下） |
| `qt6network` + `QtNetwork.pyd` | 2.0 MB | 启动即加载（见下） |
| `gifsicle.exe` / `data/` / `node_presets/` | 0.4 MB / 6 KB / 少量 | — |

运行时加载实测（`gif_node_studio.exe --test`，`QT_QPA_PLATFORM=offscreen`，`EnumProcessModules` 每 100 ms 轮询取并集）：dist 内 **132/214** 个文件被加载；未加载的 22.2 MB 里大多数是「按需才加载」，**不能当作可删**：`platforms/qwindows.dll`（非 offscreen 才有）、`imageformats/*`（Qt 按后缀加载）、各 `PIL/*.pyd`、`_ssl.pyd`/`libssl/libcrypto`（启动已加载）、`runtime/gifsicle/gifsicle.exe`（子进程）、IM 的 `IM_MOD_RL_png/gif`（运行时加载）、`node_presets/*.json`。

### 分项判定

**A. 可删（有导入表/源码双侧证据）≈ 6.6–6.9 MB**

| 目标 | 大小 | 证据 | 建议做法 |
|---|---|---|---|
| `qt6pdf.dll` + `PySide6/qt-plugins/imageformats/qpdf.dll` | 4.61 + 0.04 MB | 全 dist 内唯一导入者是 qpdf.dll；源码零 `pdf` 引用；自检未加载 | `imageformats` 是 Qt 插件**族**级粒度，`--noinclude-qt-plugins=imageformats` 会把 jpeg/gif/webp/ico/svg 一起干掉，不可取。改在 `__main__.py` 加 `--noinclude-dlls=qpdf.dll`（必要时同时列 `qt6pdf.dll`），Nuitka 选项存在（`nuitka/options/OptionParsing.py:699`）；重建后确认 qt6pdf.dll 也没被依赖扫描收进来 |
| `PIL/_avif.pyd` | 1.82 MB | Pillow 的 AVIF 解码（静态链 libavif）；项目输入后缀白名单 `_IMAGE_SUFFIXES`（`ui/ui.py:197`）无 `.avif`、IM coder 集无 avif → 本来就不支持 AVIF；`PIL/AvifImagePlugin.py:9-14` 用 `try: from . import _avif except ImportError`，`PIL/Image.py:487-492 init()` 对每个插件 `try/except ImportError` → 缺了也优雅 | `--nofollow-import-to=PIL._avif`（或 `PIL.AvifImagePlugin`）；重建后实测 webp/apng/png 导出、Image.open 不回归 |
| exe 旁 `img_resource_rc.py` 数据副本 | 0.20 MB | `__main__.py:9` 的 `--include-data-files={MAIN_DIRECTORY}/img_resource_rc.py=./` 把源码 .py 复制进 dist；但该模块同时被 `from . import img_resource_rc` 编译进 exe（`splash.py:37`、`settings_manager.py:47`），磁盘副本无读取路径 | 删掉该 `--include-data-files` 行；实测启动画面（`:/ico/logo.gif`）仍正常。⚠️ 反向验证一次，若启动画面失效再把行加回（历史上是 ADR-0085 时代为开发态 import 加的数据行，现版本已改相对导入） |

**B. 用不到但属「按需加载」，需逐项验证后再删（保守，收益 1.0–2.5 MB）**

- `tls` 插件族（`qopensslbackend.dll` 0.32 + `qschannelbackend.dll` 0.26 + `qcertonlybackend.dll` 0.10 = 0.69 MB）：只在 QtNetwork 真发 https 时用；项目无网络功能（`QtNetwork` 模块本身因 Qt.py 被加载，见 C）。族级可排除：`--noinclude-qt-plugins=tls`。
- `styles` 族 `qmodernwindowsstyle.dll` 0.23 MB：应用强制 `app.setStyle("Fusion")`（`ui/theme.py:15`），Fusion 是 Qt 内建不是插件 → `--noinclude-qt-plugins=styles` 风险低。
- `platforms` 族里 `qdirect2d.dll` 1.09 MB / `qminimal.dll` 0.06 MB：族级不能单排（要留 `qwindows.dll` 和 **`qoffscreen.dll`**——离屏自检/CI 若在冻结产物上跑 `--test` 需要它）。只能事后脚本删或接受。
- `imageformats` 族里 `qtiff.dll` 0.44 / `qicns.dll` 0.06 / `qtga.dll` 0.04 / `qwbmp.dll` 0.04 MB：Qt 只在 `QPixmap(path)`/`QMovie(path)` 加载对应后缀时用。预览路径确实走 `QPixmap(str(path))` 与 `QMovie(str(path))`（`parameter_panel.py:426,441`、`crop_overlay.py:138`），且 `.webp` 动画明确依赖 Qt 的 qwebp 插件（ADR-0144 注释）→ **至少保留 `qjpeg/qgif/qwebp/qico/qsvg` + `iconengines/qsvgicon`**（图标是 qtawesome 的 SVG-ish? 以及 `:/ico/app_icon.ico`）；其余按 `_IMAGE_SUFFIXES` 支持面验证后再说。收益小、风险中等，**建议不折腾**。

**C. 不可删（库/依赖闭包硬依赖，实测）**

- **qtawesome 字体 6.0 MB 动不了**：qtawesome `_instance()` 里对 `_BUNDLED_FONTS` 的每个 ttf 做 MD5 校验并 `load_font` 全部 12 套的 charmap/ttf（`qtawesome/__init__.py:37-99, 102-118, 146-163`；缺文件 `FileNotFoundError`，改了 `FontError`）。本项目实际只用了 6 个族：`mdi`（61 处）、`fa6s`（24）、`mdi6`（21）、`msc`（7，即 codicon）、`ri`（6）、`ph`（3）；没用 FA5/FA6 常规/brands/elusive。要裁只能 fork/patch qtawesome 收窄 `_BUNDLED_FONTS` 与 `_MD5_HASHES`——每次升级 qtawesome 要重做，收益 1–2 MB（phosphor、FA5/6、elusive 合 ~2.9 MB 里还有被用到的 ph/codicon），**建议不动**，记为「已评估否决」。
- **Qt 模块三件套 ≈5.5 MB 是 shim 拉进来的**：`import qtawesome` 时 `qtpy` 主动 import `PySide6.QtDataVisualization / QtOpenGL / QtOpenGLWidgets`（`qtpy/QtDataVisualization.py:43`、`qtpy/QtGui.py:136`、`qtpy/QtWidgets.py:136`），探针实测进 `sys.modules`，冻结产物里 `qt6datavisualization.dll`/`qt6opengl.dll` 也确在加载表；`import NodeGraphQt` 时 `Qt.py` 的 `_install/_pyside6/_setup/_import_sub_module`（`Qt.py:1862-2073`）批量预加载 `QtNetwork/QtSvg/…`，`qt6network.dll` 实测已加载。删它们要改第三方 shim，不值。
- **`av.libs` 19 MB**：`avcodec-62-*.dll` 导入表直接列出 `libx264/libx265/libSvtAv1Enc/libvpx/libdav1d/libwebp/libmp3lame/libopus/libopencore-* /libvpl/swresample/zlib1/libiconv/...`（PE 解析实测），删任一 → avcodec 加载失败。PyAV 官方 wheel 只有 full build（无 decode-only 发行），要减只能自建 FFmpeg/PyAV，且「GIF 合成(FFmpeg)」依赖 palettegen/paletteuse 滤镜与 mjpeg/gif 编码器 → 不动。
- **`numpy` 5.7 MB**：`numpy/_core/_multiarray_umath.pyd` 导入表直接依赖 `libscipy_openblas64_*.dll` → 不可拆；要省只能消除 numpy 依赖（`media/artifact_metrics.py` 等在用），属重构。
- **`runtime/imagemagick` 11 MB**：已是六阶段 minimal 集（`docs/packaging.md`），其中 coder 在根目录与 `modules/coders/` 双份是有意的兜底（packaging.md「coder 模块搜索」），不建议动。
- **VC 运行库双份**（根 `msvcp140.dll` 0.56 MB + `shiboken6/msvcp140*.dll` 0.85 MB）：PySide6 wheel 自带一份、Nuitka 根目录一份；删哪一份都可能加载失败 → 不动。
- **UPX**：`--enable-plugin=upx` 确实在压（PE 节名实测 `UPX0/UPX1`：exe、python311.dll、avcodec 等）。它换的是体积，代价是启动解压时间 + 杀软误报面（见第 6 条）——Nuitka `UpxPlugin` docstring 原文：「compresses the code at the cost of run time increases」。

### 落地顺序建议

1. 先做 A 三项（低风险，省 ~6.6 MB），每项单独重建并跑 `gif_node_studio.exe --test` + 启动画面/导出冒烟；
2. B 里只考虑 `--noinclude-qt-plugins=tls,styles`（省 0.92 MB，风险低）；
3. C 全部记「已评估、不动」；`dist` 重建后复跑一次「加载模块表 + 未加载清单」脚本核对（本轮方法可复用）；
4. 同步更新 `docs/packaging.md` 的 dist 说明（现在该页写的还是 `src/anime_gif_node_studio` 旧目录名，与本仓 `src/gif_node_studio` 不一致，顺带修）。

---

## 6. SmartScreen 拦安装包下载 / Defender 拖慢首启：加数字签名或元数据（版本号等）有没有缓解

### 结论

- **数字签名：对 SmartScreen 有实质作用，但消除不了首日警告**（信誉按「发布者证书 + 文件哈希」两条线累计，新签名的文件仍可能先警告，需数周、数百次干净安装；同一证书下的后续版本可以继承证书信誉）。对 Defender 的启发式误报是**降低概率**而非豁免（官方文档只承诺 SmartScreen 语义，AV 行为无承诺）。
- **版本元数据（FileVersion/ProductName/CompanyName 等）：对 SmartScreen/Defender 无缓解作用**（不在 SmartScreen 的两个信号里）。它的价值在文件属性、事件日志/崩溃报告、企业软件清单与 Inno 卸载信息一致性——该补，但别指望它治 SmartScreen。
- 目前产物：**exe 没有任何版本资源（FileVersionInfo 全空）、未签名**（`Get-AuthenticodeSignature` = NotSigned）。CI 只生成了 Python 层 `version_info.py` 和 iss 的 `MyAppVersion`，**没给 Nuitka 传 windows 元数据参数**，所以 PE 里是空的。
- 另有一个比签名更立竿见影的嫌疑项：**UPX 压缩**（第 5 条：exe/python311/avcodec 都是 UPX 节）+ **首次运行要写/扫 214 个文件** + 下载文件的 Mark-of-the-Web 触发 Defender 云查（见下）。Nuitka 手册自述：「Binaries compiled on Windows with default settings of Nuitka and no further actions taken might be recognized by some AV vendors as malware.」

### 外部依据（已取原文）

- Microsoft Learn《[SmartScreen reputation for Windows app developers](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation)》（文档 `ms.date: 05/04/2026`）：
  - 两个信号：**Publisher reputation**（是否签名、证书是否可信发布者）与 **File hash reputation**（该文件是否被大量用户下载且无恶意行为）；「Even when signed, a newly created binary could still show a SmartScreen warning until its hash or publisher certificate accumulates sufficient evidence of positive reputation.」；「When a file is not signed, SmartScreen reputation must build for each new version of your files, starting with zero reputation. Reputation cannot transfer from previous versions unless both were signed using the same publisher identity.」
  - 表：无签名 = 「Strong warning — "Windows protected your PC"; user must choose "Run anyway"… Enterprise policy can prevent continuation entirely」；自签名 = 同无签名；OV/EV 有效证书 = 显示 verified publisher name、仍先警告。
  - **EV 证书自 2024 年起不再绕开 SmartScreen**（原文：「EV certificates no longer bypass SmartScreen… Paying a premium for EV solely to avoid SmartScreen warnings is no longer justified.」）。
  - Microsoft 对非商店分发的推荐是 **Artifact Signing（原 Trusted Signing）**，约 $10/月，需身份验证；**地域限制：组织限美国/加拿大/欧盟/英国，个人开发者限美国/加拿大**（→ 国内个人用不了）。
  - Win11 上 **Smart App Control 会直接阻止无正信誉的未签名文件**（比 SmartScreen 更严；签名检查针对所有可执行文件，不限于下载来的）。
  - 消费端**没有**人工提交 SmartScreen 审核的通道（「no need (or mechanism) to manually submit a file for SmartScreen reputation review for consumer endpoints」），只有企业 IT 可通过 [WDSI 提交](https://www.microsoft.com/en-us/wdsi/filesubmission) 加速受管部署信任。
- Microsoft Learn《[Code signing options for Windows app developers](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options)》：
  - 对照表：Microsoft Store MSIX（Store 重签，**无警告**、免费）；Azure Artifact Signing ~$9.99/月（信誉随时间积累）；OV 证书 $150–300/年（与 Azure 等效）；EV $400+/年（2024 起与 OV 同，不再推荐专为 SmartScreen 买）；自签名仅开发用；无签名 = Strong block。
  - **开源项目可申请 [SignPath Foundation](https://signpath.org)**：免费、OV 级、托管流水线签名（本仓 MIT 符合候选资格，仍需按其条款审核）。
- Microsoft Learn《[Configure block at first sight in Microsoft Defender Antivirus](https://learn.microsoft.com/en-us/defender-endpoint/configure-block-at-first-sight-microsoft-defender-antivirus)》：对来源于 Internet 区/下载的可执行文件，云保护后端做不出判定时「Microsoft Defender Antivirus locks the file and uploads a copy to the cloud」再做分析后才放行/拦截 → **新下载的未签名 exe 首启被「锁住等云查」是机制性行为**，与下载来源（是否有 MOTW）强相关。
- Nuitka 官方手册「Windows Virus scanners」：「Binaries compiled on Windows with default settings of Nuitka and no further actions taken might be recognized by some AV vendors as malware. This is avoidable, but only in Nuitka commercial there is actual support and instructions for how to do it.」→ 误报是 Nuitka 默认产物的已知问题，官方把「降低误报」放到商业支持。（社区贴士如「加 `--windows-product-name/--windows-file-version` 降可疑度」属经验性推断，无官方背书。）

### 具体建议（均为下一轮可选动作，按性价比排序）

1. **给 exe 补 PE 元数据（低成本，现在确实是空的）**：`__main__.py` 的 `# nuitka-project:` 指令可加 `--windows-company-name`、`--windows-product-name`、`--windows-file-description`、`--windows-file-version`、`--windows-product-version`（Nuitka 4.1.3 选项存在：`nuitka/options/OptionParsing.py:2056-2102`；公司名可用 `mwtjc`，产品名 `GIF Node Studio`，版本取 CI 生成的 tag 去掉 `v`、四段式 `x.y.z.0`）。⚠️ 指令写在 `__main__.py` 里是静态文本、拿不到 CI 变量 → 让 CI 在构建前用 sed 改 `__main__.py` 的版本行，或改用独立 `.nuitka-project.yaml` 让 CI 生成（当前仓库用指令式，改动量很小）。Inno 侧 `SetupIconFile/AppVersion` 已有，`VersionInfoVersion` 由 AppVersion 派生；可另加 `VersionInfoCompany/Description`。
2. **去掉 `--enable-plugin=upx`**（只留 `pyside6`）：首启少一层 UPX 解包；exe/avcodec/python311 变成未压缩 PE，**面积换「不再像加壳程序」的观感**，同时减少杀软启发式命中面（Nuitka 手册也把默认产物误报与压缩/加壳类特征关联；UPX 插件自述代价是运行时）。代价：dist 体积上升（upx 前大小需实测，估计 +10~20 MB），首启磁盘读多但解包少，通常首启反而更快。**建议实测 A/B 首启耗时与 Defender 拦截率**。
3. **签名**：MIT 开源 → 优先申请 **SignPath Foundation**（免费 OV 级，CI 内签安装器 + exe；注意其条款要项目有公开仓库/可验证构建/持续维护，个人项目也可能被拒，需自行判断投入）；备选 OV 证书（$150–300/年，2023 起 CA/B 规则要求密钥在 HSM/USB token，CI 签名要托管签名服务，成本上去了）。**别买 EV**（2024 起对 SmartScreen 无差别）。签哪些文件：Inno 安装包 `setup/gif-node-studio_x.y.z_setup.exe` 必签（用户下载/双击的是它，MOTW 与 SmartScreen 判定在它身上），其内 exe 可一并签（安装器自带 `SignTool` 运行段或构建后签 exe 再打 Inno）。
4. **预期管理**：签名后首日仍会弹「Windows 已保护你的电脑」，只是发布者变成你的名字；警告消失靠时间 + 下载量（文档：几周到数百次干净安装，无固定阈值，且无人工审核通道）。同时注意 Win11 **Smart App Control**：对未签名文件是直接阻止、无「仍要运行」——若目标用户开了 SAC，不签名等于装不上；这是签名比 SmartScreen 更强的理由。
5. **Defender 首启拖慢的其它可疑点**：① MOTW 导致 block-at-first-sight 云查（见上，签名 + 一定信誉后缓解）；② 安装/首启解压 214 个文件被实时保护逐个扫（体量不大，主要成本是 UPX 解包与首次页错误）；③ **不建议**让用户加 Defender 排除项（安全风险，非产品应要求）。
6. 不做的事：不必为 SmartScreen 去做「装元数据/改文件名骗启发式」这类无依据操作；自签名证书（无信任根）起反作用，不能用。

### 参考来源（建议写进决策时引用）

- https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation
- https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options
- https://learn.microsoft.com/en-us/defender-endpoint/configure-block-at-first-sight-microsoft-defender-antivirus
- https://signpath.org（Foundation 条款）
- Nuitka User Manual → Typical Problems → Windows Virus scanners
- 本仓 `scripts/innoSetup.iss`、`.github/workflows/win-release-gitea.yml`（CI 的版本注入现状）

---

## 7. 方案存档构造是否适合资源打包（存档内含输入文件）

### 结论

**当前构造「适合做基础、不适合直接打包」**：存档是纯 JSON、运行时产物不进 JSON（这是好底子），但缺三样东西——**格式标识/版本、资源清单、路径间接层**；而且输入文件是绝对路径（随包预设里就带着作者机器的路径）。要资源打包，先做「格式演进 + 路径抽象」，再考虑 zip 容器；大视频场景需明确「轻量打包」边界。

### 现状与证据（实测存档内容）

- 顶层只有三个键：`graph` / `nodes` / `connections`（`logo.json`、`序列GIF化.json`、`samples/*` 全部如此）。**没有 `format`/`version`/`schema` 字段**。
  - `graph` 段：`layout_direction / acyclic / pipe_collision / pipe_slicing / pipe_style / accept_connection_types:"{}" / reject_connection_types:"{}"`（库 `_serialize` 固定写出，`graph.py:1742-1750`）。
  - `nodes`：`uuid → {type_, name, pos, width, height, selected, custom:{…, node_parameters:{…}}, …}`；`custom` 里参数**存了两份**（扁平参数 + 旧 `node_parameters` 副本，`docs/data-model.md` 之外的遗留）。
  - `connections`：`[{in:[节点id, 端口名], out:[节点id, 端口名]}]`。
- **输入文件 = 绝对路径字符串**，存在 `custom.path`：
  - 随包预设 `src/gif_node_studio/node_presets/T_FAM_STANDBY_A_TYPEC_01.json` 内 `"path": "<media-dir>/T_FAM_STANDBY_A_TYPEC_01.mp4"`（两份，扁平+嵌套都含）；
  - `samples/风格化.json`：`C:/Users/<user>/Downloads/…mp4`、`C:/Users/<user>/Videos/…mp4`；`samples/huge.json`：`C:/Users/<user>/Downloads/【東方】….mp4`；`samples/旧存档/0002.json` 同款。
  - 节点执行处直接 `Path(path)`（`nodes/input_nodes.py:63,105,149,190`），**没有相对路径解析**（`_read_session_compat`/`sanitize_session_data` 只清洗参数与端口名，见 `ui/session.py`，不碰路径）。
- 运行时产物**不入存档**：`save_session_clean` 只序列化 `graph.serialize_session()`（`ui/session.py:33-45`），`MediaManifest/SequenceArtifact/output_data/preview_output/output_metadata` 都是节点运行期字段，不进 JSON；缓存落在 workspace（`%LOCALAPPDATA%\Ghooost\GIF Node Studio\cache`）。→ 打包只需带**输入**，产物可再生，无需（也不应）打包 cache。
- 图片序列输入只存「首图路径」：`ImageSequenceInputNode` 的 `path` 是「序列首图」，兄弟帧在 `execute` 时由 `discover_numbered_sequence(path)` 展开（`input_nodes.py:99-112`）→ 打包时按同一规则枚举同目录同前缀编号文件。
- 同一输入被多节点引用很常见（`samples/风格化.json` 同一条路径出现多处；`T_FAM` 预设里同文件两份）→ 打包需按源路径去重。

### 建议的路径（分两层，先做便宜那层）

1. **第 1 层（不换容器，推荐先做）——相对路径 + 格式头**：
   - 存 `"format": "gif-node-studio-session"`、`"version": 1`，顶层新增 `"resources": {id: {original_path, size, sha256, kind}}`（无此键 = 旧绝对路径模式，`sanitize_session_data` 只遍历 `nodes`，顶层多键兼容，向后读老档无影响）；
   - 保存时把 `custom.path` 转成相对存档目录的路径（或在「同目录/子目录」时写成 `res://` 键），加载时按存档所在目录还原为绝对路径；找不到文件在 `SessionLoadReport` 里报「缺失资源」。
   - 收益：整目录拷走就能用；为下一步 zip 打包留好接口。
2. **第 2 层（容器）——zip 资源包（`.gifproj` 之类）**：
   - 容器：zip（`project.json` + `assets/<sha256前若干位><原名>`，可选 deflate/store）；多节点共享同一源 → 按 sha256 去重；
   - 加载：解包到受控目录（用户缓存/临时目录，带路径穿越防护、磁盘配额与清理策略），再把 `res://` 键重写成落盘绝对路径后走现有反序列化；或为「仅内存」路径改造执行端（不推荐：后端大量按 path 读写）；
   - 体积风险要正视：视频输入动辄几百 MB–GB，zip 只适合「小型/可分享工程」；给用户两个档：**链接模式（只存相对路径，不打入文件）** 与 **打包模式（内嵌资源）**，超过阈值提示；
   - 安全：解包入口必须校验条目路径、限制总大小与文件数；资源文件后缀走白名单。
3. 若产品上暂不想碰容器：至少把随包预设 `T_FAM_STANDBY_A_TYPEC_01.json` 的绝对路径清掉/改空（现状等于把作者本机路径发给每个用户，属隐私与可用性双问题）。

### 工作量粗估（供排期，不含本次）

- 第 1 层：`session.py` 保存/读取两侧路径转换 + 顶层 format/version + 缺失资源报告 + 测试，约 1–2 人日。
- 第 2 层：容器读写、去重、下载/导入 UI、资源缺失态、旧档迁移测试，约 3–5 人日，另加决策记录（格式字段与容器选择属新 ADR）。

---

## 附：散点提醒（本轮顺带发现，未单列）

- `docs/packaging.md` 里大量旧目录名 `src/anime_gif_node_studio`、`anime_gif` 命名与现仓 `src/gif_node_studio` 不一致；`innoSetup.iss` 的 `MyAppVersion 0.4.0` 与 `pyproject.toml` 的 `version = "0.0.0"` 不一致（CI 按 tag 覆盖 iss，但 py 侧 version 仍 0.0.0）。
- 工作区 `dist/` 是 8-22 旧构建（缺 gifski 运行时与 3 份预设）——任何打包结论落地前先重建一次。
- 探针里发现 `import qtawesome` 会经 `qtpy` 连带导入 `PySide6.QtDataVisualization` 等（第 5 条）；`NodeGraphQt` 建立节点时 `create_node(selected=True)` 默认选中新节点（第 2、4 条）。
