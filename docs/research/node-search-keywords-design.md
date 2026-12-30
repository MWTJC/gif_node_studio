# 节点「检索关键词」属性与 Tab 检索改绑设计（评审稿）

> **状态：已落地（2026-12-30，ADR-0180）。**
>
> 需求来源（2026-12-30 用户）：
> 1. 给节点增添「检索关键词」属性——用户若只清楚「开闭」这类基本算法名，也能搜到「形态学运算」节点；
> 2. **废弃现有 Tab 搜索弹窗**，检索统一由侧栏（节点库顶部）检索框承担；Tab 搜索的便利在于全程键盘添加节点，
>    后续把 Tab 键直接定到检索框，并把检索框完善到同等水平（同一轮做）；
> 3. 关键词**一次全量补齐**；**关键词本身已被节点名称包含的不补**；关键词规则写入节点写作指南、作为非必要项。
>
> 前置：ADR-0172（侧栏过滤框 + 分类折叠，档位 1）、
> [节点库检索调研](node-library-search.md)（现状数字、同类先例与档位 2/3 划分）、
> [形态学运算节点设计](morphology-ops-design.md)（第一个挂关键词的节点）。

## 0. 结论速览

- 节点声明新增 `NodeDefinition.keywords: tuple[str, ...] = ()`：别名 / 同义词 / 英文名 / 算法名，
  **只用于检索**，不显示、不进存档、不参与执行。62 个节点类一次补齐（`morph_clean` 随标题改名同步）。
- 检索语料 = **节点标题 + keywords**；口径沿用 ADR-0172（子串、空白分隔多词 AND、忽略大小写），
  收进一个纯函数 `matches_query(definition, query)`，侧栏过滤框改用它。
- **Tab 搜索弹窗废弃，Tab 键改绑侧栏检索框**：`actions.py` 的 `node.search`（快捷键 Tab）处理函数
  从 graph 级 `toggle_node_search`（→ NodeGraphQt `TabSearchMenuWidget`，QMenu 弹窗、只有中文标题、
  Windows 上无输入法上下文）换成 MainWindow 方法「聚焦 `library_filter`」；
  检索框补齐**键盘化**（↑↓ 选当前项、Enter 添加、Esc 清空 / 退焦、说明面板联动）＝ 原 Tab 弹窗的
  「全程键盘添加节点」能力，顺带中文输入法问题自然消失（QLineEdit 正常 IME）。
- **不新建搜索弹窗**（原调研档位 2 的「自建非 Popup 弹窗」取消），档位 3 的收藏 / 最近使用 / 画布内查找
  仍待定，不在本轮。
- 关键词规则：**不写标题已包含的词**（标题本来就在语料里）；构造期校验；`node-authoring-guide` 补一节，
  **标为非必要项**（不强制每个节点都写）。

## 1. 现状（取证）

| 入口 | 语料 | 匹配口径 | 实现位置 | 中文输入 |
|---|---|---|---|---|
| 节点库顶部检索框（ADR-0172，2026-12 已落地） | 库按钮文本 = 节点**标题** | 子串、多词 AND、忽略大小写；命中分类强制展开、无命中分类整组隐藏 | `ui/ui.py` `_apply_library_filter`（`button.text().lower()`）；控件 `ui/widgets.py` `LibraryFilterEdit`（QLineEdit，Esc 清空） | 正常 |
| Tab 节点搜索（快捷键 Tab，菜单「节点 → 节点搜索」） | `node_factory.names` 的键 = 类级 `NODE_NAME`（中文标题） | 子序列正则 `'.*?'.join(key.lower())`（NodeGraphQt 0.6.44 `widgets/tab_search.py` `_fuzzy_finder`） | `ui/actions.py` `node.search`（handler = `hotkeys/hotkey_functions.py` `toggle_node_search(graph)` → `graph.toggle_node_search()`） | **不可用**：弹出的是 QMenu（Qt.Popup），Windows 不给输入法上下文（ADR-0172 记录） |
| 悬停说明面板 | `node_help_by_kind(kind)` 的 help 文本 | 仅显示，不参与检索 | `ui/ui.py` `_refresh_help` / `nodes/registry.py` | — |

- 节点库布局：`MainWindow._build_node_library` 里 `filter_row`（`library_filter` + 全部折叠按钮）在滚动区之上、
  左侧 dock 顶部——即用户说的「左上角检索框」。
- 同类先例（[调研 §2](node-library-search.md)）：Unreal Blueprint 节点 `Keywords` 元数据（同义词可搜）、
  ComfyUI / Substance Designer 搜索覆盖来源与分类。
- **NodeGraphQt 的 Tab 弹窗无法加关键词**：`TabSearchMenuWidget` 只吃 `node_dict`（`node_factory.names`）的键，
  往 `names` 注册别名会让菜单出现「开闭」「腐蚀」等重复条目（`build_menu_tree` 按名字建 QAction）。
  与其在第三方弹窗上打补丁，不如按用户裁定废弃它、把 Tab 键交给检索框。

## 2. 属性定义

```python
@dataclass(frozen=True)
class NodeDefinition:
    kind: str
    title: str
    category: NodeCategory
    icon: QIcon
    inputs: tuple[PortDefinition, ...] = ()
    outputs: tuple[PortDefinition, ...] = ()
    params: tuple[ParamDefinition, ...] = ()
    panel: PanelSpec = PanelSpec()
    keywords: tuple[str, ...] = ()          # 新增：检索关键词（同义词 / 英文名 / 算法名），仅用于检索
```

- **语义**：用户可能说出口的词，**不是**效果叙述（效果在 `help`：
  「只说输入→输出 + 每个参数一句直观效果」，作者指南 §help 文案）。
- **存储形态**：统一小写、去重、去首尾空白；条目可以是短语（含空格），整条作为一个匹配单元。
- **构造期校验**（`NodeDefinition.__post_init__`，与 `enabled_when` / `port.param` 校验同处）：
  ① 元素 `str` 且 `strip()` 非空；② 全小写（或归一化）；③ 去重；④ **不得是标题的子串**
  （`keyword in title.lower()` 即报错——已拍板规则：标题已包含的词不写）；⑤ 不得等于其它节点的标题。
- **不进存档 / 预设**：定义期元数据，`custom` 只存参数，`sanitize_session_data` 不涉及；旧存档零影响。
- **单一源头**：关键词只写在节点类自己的 `NodeDefinition(...)` 里；不建 kind→关键词 表，不在 `ui/` 里写关键词。
- **可选性**：`keywords` 默认空元组 → 不写也能过；作者指南里作为非必要项。

## 3. 匹配口径（唯一实现）

```python
def matches_query(definition, query: str) -> bool:
    """节点是否命中检索词：标题 + keywords 任一命中；空白分隔多词 AND；忽略大小写。"""
    tokens = [token for token in query.lower().split() if token]
    if not tokens:
        return True
    corpus = (definition.title.lower(), *definition.keywords)
    return all(any(token in text for token in corpus) for token in tokens)
```

- 与 ADR-0172 现状逐条一致（子串、多词 AND、忽略大小写），只是语料多了 keywords；
  不同 token 可落在不同条目上：`形态学 腐蚀` = 标题命中「形态学」+ 关键词命中「腐蚀」→ 命中。
- 位置：`nodes/definitions.py` 或 `nodes/registry.py` 的纯函数（只一处），`ui/ui.py` 调用它——
  匹配规则不进 ui。
- **不拿 help 全文当语料**（噪音大、改文案即改搜索行为）；**不做拼音**（要新依赖）；**不自动采集参数下拉标签**
  （「无仿色」这类词会串到别的节点）；**不做子序列模糊**（沿用子串口径，简单可预期）。

## 4. 界面落点：检索框 + 键盘化（接替 Tab 弹窗）

### 4.1 Tab 键改绑

- `ui/actions.py`：`ActionDef("node.search", "节点搜索", "mdi6.magnify", shortcut="Tab", handler=…)`
  —— **handler 由 graph 级 callable（`toggle_node_search`）改成 MainWindow 方法名**（如
  `"focus_library_search"`；`_resolve_handler` 对 str 走 `getattr(self, name)`）。
  菜单栏「节点 → 节点搜索」与画布右键「节点 → 节点搜索」两个入口自动跟着走新逻辑（都是同一 ActionDef）。
- `MainWindow.focus_library_search()`：`node_library_dock` 若隐藏先 `show()` + `raise_()`；
  `library_filter.setFocus()` + `selectAll()`（重复按 Tab = 重新聚焦并全选，直接输入即覆盖）。
- 旧函数 `hotkeys/hotkey_functions.toggle_node_search` 不再被引用（实现时删掉，避免死代码）；
  NodeGraphQt 内置弹窗保留在库里但不再被唤起（不 patch 第三方）。

### 4.2 键盘操作（对齐原 Tab 弹窗的「全程键盘添加节点」）

| 键 | 行为 |
|---|---|
| 输入（含中文输入法） | 过滤（现有 `textChanged → _apply_library_filter` 不改）；过滤结果当前项重置为**第一个可见按钮**（无命中则无当前项）；「没有匹配的节点」空态照旧 |
| ↓ / ↑ | 在**可见**按钮之间移动当前项：跳过隐藏按钮、跨分类；首尾不回绕；滚动跟随（`ensureWidgetVisible`） |
| Enter | 添加当前项节点：等价于点该按钮（`create_node(kind)`，含现有创建逻辑/落点）；无当前项时无操作 |
| Esc | 有文字 → 清空（现有行为，见 `LibraryFilterEdit.keyPressEvent`）；无文字 → 焦点还给画布（`graph.setFocus()`），清当前项 |
| Tab（焦点已在检索框内） | 吞掉（不重聚焦、不让 QLineEdit 当制表符），避免与 QAction 冲突（验证项 V2） |
| 鼠标 hover | 同步当前项（复用 `_on_library_hover`，说明面板联动） |
| 焦点离开检索框（点画布等） | 清当前项高亮；过滤文字保留（现有行为：靠清空按钮 / Esc 清空） |

- **当前项的实现**：`MainWindow` 持一个 `_library_active_button`（与 `_hovered_button` 统一为同一个指针，
  或明确同源）；按钮用动态属性 `active` + QSS 高亮（焦点在输入框，`button` 拿不到 `:focus`），
  视觉与 hover 近似即可；键盘移动/重置时同时刷新说明面板（`_refresh_help`）。
- **键盘移动时焦点留在检索框**（不 `setFocus` 按钮），这样输入、Enter、Esc、连续 ↑↓ 都不断档。
- **Enter 添加后的状态**：按现有 `create_node(kind)` 的逻辑（新节点落点、选中、面板切换）——不做特殊分支；
  检索框文字保留（方便连续添加同类或改词）。
- **与拖到画布（ADR-0176）的关系**：不动；键盘 Enter 添加走的是「点库按钮」这条路（现有点击创建）。

### 4.3 菜单文案与旧问题

- 菜单项名保留「节点搜索」（中文可输入后名副其实）；`hotkey_functions` 里旧的 `toggle_node_search` 删除。
- ADR-0172 记录的「Tab 弹窗无中文输入法」问题随之消失——QLineEdit 走正常 IME，无需自建弹窗。
- 原调研档位 2（自建非 Popup 搜索弹窗）**取消**；档位 3（收藏 / 最近使用 / 画布内查找）**待定**，不在本轮。

## 5. 关键词怎么写（规范 + 首批示例）

规则（写入 `docs/node-authoring-guide.md`，**非必要项**）：

1. 每条 2–10 个；关键词必须**不在标题里**（标题已含的词不写——构造期校验会拦）。
2. 写「用户会打的词」：算法名（开闭 / 腐蚀 / 膨胀）、同义词（去白边 / 抠像 / 减色 / 负片）、
   英文与工程缩写（morphology / erode / dither / levels / crop / fps）。
3. 不写别的节点的标题、不写泛词（处理 / 图片 / 设置 / 工具）。
4. 下拉选项里的算法名可以当关键词（腐蚀 / 膨胀 / 先开后闭）。

首批示例（**按「标题已含的不写」已过滤**；其余节点实现时同规则补齐）：

| kind | 标题 | keywords |
|---|---|---|
| `morph_clean` | 形态学运算 | 开运算、闭运算、开闭、腐蚀、膨胀、结构元、形态学梯度、白边、morphology、erode、dilate |
| `edge_smooth` | 保边平滑 | 模糊、降噪、去噪、双边、磨皮、kuwahara、bilateral |
| `median_filter` | 中值去斑 | 降噪、噪点、杂点、滤波、median、despeckle |
| `levels` | 色阶 | 黑场、白场、伽马、gamma、levels |
| `color_quantize` | 颜色量化（IM） | 减色、调色板、仿色、抖动、颜色数、quantize、palette、dither |
| `super_key` | 超级键 | 抠像、去背、透明、绿幕、key、chroma |
| `color_key` | 颜色键 | 抠像、去背、透明、容差、key、chroma |
| `rotate` | 旋转 | 角度、摆正、倾斜、rotate、rotation |
| `sequence_crop` | 画面裁剪 | 裁切、剪裁、框选、crop |
| `percent_scale` | 百分比缩放 | 缩放比例、改尺寸、放大缩小、scale、resize |
| `binarize` | 二值化 | 阈值、黑白、threshold |
| `invert` | 反相 | 负片、反色、invert、negate |
| `gif_optimize` | GIF 优化（gifsicle） | 压缩、体积、压缩率、lossy、optimize |
| `gif_export_ffmpeg` | GIF 合成（FFmpeg） | 导出、编码、export、palettegen |
| `frame_freeze` | 帧冻结 | 定格、停留、freeze、hold |
| `sampling` | 抽帧 | 降帧、帧率、fps、sample |
| `pan_scroll` | 平移滚动 | 跑马灯、移动、pan、scroll |

## 6. 拍板结论（2026-12-30）与已否决

| # | 问题 | 结论 |
|---|---|---|
| A | Tab 搜索怎么处理？ | **废弃 Tab 弹窗**；Tab 键改绑侧栏检索框（`node.search` handler 换 MainWindow 方法）；检索框补齐键盘化（↑↓ / Enter / Esc / 说明面板联动），同轮完成；不新建搜索弹窗 |
| B | 检索语料 | 标题 + `keywords`；口径沿用 ADR-0172 |
| C | 关键词覆盖 | **62 个节点一次补齐**；**标题已包含的词不写**；写入作者指南、**非必要项** |
| D | 拼音 / 收藏 / 最近使用 / 画布内查找 | 不做（拼音需新依赖；收藏与画布内查找留档位 3 待定） |

**已否决**：把 keywords 注册进 `node_factory.names`（Tab 菜单重复条目）；自建非 Popup 搜索弹窗
（Tab 已改绑检索框，弹窗不再需要）；help 全文当语料；自动采集参数下拉标签；拼音与子序列模糊。

## 7. 实施清单（批复后，按 [作者指南](../node-authoring-guide.md)）

| 步 | 文件 | 动作 |
|---|---|---|
| 1 | `nodes/definitions.py` | `NodeDefinition.keywords` 字段 + `__post_init__` 校验（类型/空串/小写/去重/不得含于标题/不得撞别的标题——最后一条需要全量视野，可放测试单测而非构造期）；`matches_query(definition, query)` 纯函数 |
| 2 | `nodes/*_nodes.py` | 62 个节点类补 `keywords=(...)`（按 §5 规则）；`morph_clean` 与形态学运算改名同改 |
| 3 | `ui/actions.py` + `ui/hotkeys/hotkey_functions.py` | `node.search` handler 改 MainWindow 方法名（`"focus_library_search"`）；删 `toggle_node_search` |
| 4 | `ui/ui.py` | 新增 `focus_library_search`；`_apply_library_filter` 改 `matches_query(button.definition, text)`；当前项状态（`_library_active_button`，与 `_hovered_button` 同源）+ ↑↓/Enter/Esc 处理（`LibraryFilterEdit` 的 keyPressEvent 或 MainWindow eventFilter）+ 属性高亮 + `ensureWidgetVisible` + 说明面板联动 |
| 5 | `ui/widgets.py` | `LibraryFilterEdit` 扩键处理（↑↓ Enter Tab 吞掉；Esc 两步：清文字 → 退焦信号）；`LibraryButton` 高亮属性 QSS |
| 6 | 测试 | `tests/test_node_search_keywords.py`（关键词契约 + `matches_query` 口径 + 关键词能搜到）；`tests/test_node_library_filter_collapse.py` 扩（「开闭」命中且仅命中形态学运算、`morph` 命中、多词 AND、命中来源 = 关键词）；新建 `tests/test_library_keyboard_search.py`（Tab 聚焦并全选、↑↓ 跳过隐藏项、Enter 添加节点、Esc 两步、无命中 Enter 无效、hover 与键盘同源、过滤变化重置当前项、焦点离开清高亮） |
| 7 | 文档 | 作者指南 §3 补「`keywords`（可选）：检索关键词，标题含的词不写」；`docs/nodes/README.md` 说明检索覆盖关键词；本稿标已落地；新 ADR + 索引；ADR-0172「Tab 中文输入待修」条目在 ADR 里注明已由本条取代 |

## 8. 测试要点

- **契约**：全量节点 `keywords` 为 `tuple[str, ...]`、非空串、全小写、无重复、**每个词都不是标题子串**、
  不重复其它节点标题。
- **口径**：空串恒真；大小写不敏感；多词 AND；命中标题 / 命中关键词 / 两词分别落在标题与关键词；
  无命中返回假。
- **过滤框**：输入「开闭」→ 可见集 = 含该关键词的节点（形态学运算）；`morph` 同理；原有标题子串查询结果
  不回归（若某既有断言因新关键词多出命中，属预期，随本决策更新该断言并在 ADR 说明）。
- **键盘**：Tab 从画布触发聚焦（`node.search` ActionDef 触发）且文字全选；↑↓ 只在可见按钮间移动；
  Enter 调 `create_node(kind)` 一次（新节点出现）；Esc 清空 → 再 Esc 焦点回画布；无命中 Enter 不创建；
  过滤变化后当前项 = 首个可见按钮；离开焦点清高亮；说明面板跟随当前项。
- **验证项 V1**：Tab 键在检索框聚焦时不被 QAction 再次触发、也不被 QLineEdit 吞成制表符（实现时实测，
  二选一处理：eventFilter 或 `QAction.setShortcutContext`）。
- **验证项 V2**：Tab 键在画布/节点面板有焦点时触发；在文本输入控件（如文件路径框）有焦点时不被抢
  （现有 QAction 行为需确认，若冲突则 `ShortcutContext.WidgetWithChildrenShortcut` 之类处理）。

## 9. 风险

- **关键词命中扩大既有查询结果**：语料只增不减；既有过滤测试里「输入 X 只命中 N 个」这类断言若被新关键词
  打破，属预期变化，更新期望口径（改按 title+keywords 计算）并在 ADR 记录。
- **校验时机**：构造期校验失败会打断目录构建（启动路径），所以规则保持窄（类型/空串/小写/去重/含于标题），
  语义审查靠评审与测试。
- **键盘当前项与 hover 双状态**：必须同源（一个变量），否则说明面板与 Enter 目标不一致——测试覆盖。
- **Tab 键冲突**：在检索框内有焦点、或有其它输入控件有焦点时的 Tab 行为需实测（V1/V2），
  QAction 默认 WindowShortcut 可能拦截——这是本设计唯一需要实现期拍板的细节。
