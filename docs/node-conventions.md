# 节点体系约定

> 用户强制约定，与 某个旧项目的 `某种功能模块` 一致。

## 构造注入声明（`TestModule`模式）

- 每个具体节点类在**自身的无参 `__init__`** 中，把完整声明通过
  `super().__init__(definition=NodeDefinition(...), help=...)` 传给基类 `StudioNode`，
  等价于 `TestModule` 的 `super().__init__(test_type=..., name=..., ...)`。
- `StudioNode.__init__(self, definition, *, help="")` 把声明存入 `self.definition`，并
  `self.NODE_NAME = definition.title`（实例遮蔽类属性，使新创建节点按声明标题命名）。
- 声明只存在于实例上（`self.definition`），**不得**放模块级全局变量，也不得拆成平行类属性。

## 面板声明（`PanelSpec` + 接管型参数，ADR-0140）

- **禁止覆写 `create_panel()`**：面板完全由节点声明驱动，
  `ParameterPanel(definition)` 单参数构造（基类默认实现即全部行为）。
- **显示/装饰特征** → `NodeDefinition(..., panel=PanelSpec(...))`：
  - `scrub_frames=True` —— 预览区加可拖动帧滑条（不承载参数值）；
  - `preview_1to1=True` —— 预览框按素材原始像素 1:1（框 = 物理像素 ÷ 当前 DPR）；
  - `preview_bg_param="..."` —— 该 bool 参数变化只刷新预览框背景色，不触发运行；
  - `export_enabled=True` —— 面板显示「导出…」按钮。
- **接管型复合控件** → params 里声明 `TakeoverParam` 子类（如
  `RazorCutParam` / `CropOverlayParam`）：
  - `owned` —— 接管（不生成常规行）的参数名；值由控件统一读写；
  - `linked` —— 保留常规行并联动本控件的参数名（如裁剪纵横比下拉）；
  - `data_source` —— 外部数据源需求（`"sequence_frames"` / `"first_frame"`），
    ui 按 `panel.takeover_data_sources()` 能力探测喂数据，不再按节点 KIND 特判；
  - `widget_factory` —— 控件工厂 `callable(panel, param) -> QWidget`，定义在
    控件侧模块（声明层不 import Qt）。
  - 接管控件契约：`values()` / `set_values(dict)` / `changed` 信号，可选
    `gesture_begin` / `gesture_end` / `geometry_changed` / `refresh_dpr` /
    `release_content` 与数据源方法。新增交互组件只需「参数类型 + 复合控件」，
    **面板与 ui 无需改动**。
- 存档兼容：`default=None` 的接管声明（纯声明，如裁剪）不进入参数字典/模型
  属性；有默认值的接管声明（如剃刀 `cut`）照常参与属性与存档。

## 允许保留的类属性（仅限框架契约或单类执行常量）

- `NODE_NAME` — NodeGraphQt 注册索引与 Tab 搜索按类级读取（`NodeItem` 注册必需）。
- `MEDIA_KIND`（输入族）/ `CHANNEL`（颜色族）— 被共享的 `classmethod execute` 读取的每类执行常量。
- `EXPORT_KIND` / `CACHE_FILENAME`（导出终端节点）— `ui/ui.py` 按类属性派生导出按钮
  分派与固定缓存保留，不再平行维护 kind 字符串集合/缓存文件名常量（关键 ADR-0051）。
- `PORT_COLORS` / `__identifier__` — 家族共享常量。

## 注册表与目录派生

- 唯一有序注册表：`NODE_CLASSES`（当前 48 个具体类）。
- 由于声明只在实例上，目录按 `TestModuleLib.get_all_test()` 的方式**实例化每个类一次**并记忆化
  （`_definitions_by_class()`），再派生：
  - `node_definitions()` — 目录（类别分组、按钮标题）；
  - `node_class_by_kind(kind)` — kind → 类（`create_node` 用）；
  - `definition_by_kind(kind)` — kind → 定义。
- 实测：目录构建（实例化 48 个节点）约 **57 ms**，缓存后 kind 查找约 **4 µs**；
  目录只在 QApplication 存在时调用（运行时安全）。
- 禁止平行注册表（`NODE_DEFINITIONS` / `NODE_TYPES_BY_KIND` / `NODE_HELP` 等历史形态已移除）。

## 族基类

- `InputNode` / `ManifestNode` / `SequenceNode` / `ColorAdjustmentNode` 只拥有共享行为
  （源解析、必填输入校验 `require_input`/`manifest`/`sequence`、通道类执行），无自身 `__init__`。

## 元数据展示（节点自身定义，默认行为接管）

- 输出元数据由**节点自身**通过继承定义：基类 `StudioNode.describe_output(output)`
  （类方法）为默认行为——按输出值类型给出通用摘要；无特殊需求时**不覆写**。
- 需要自定义展示的节点在类内覆写 `describe_output`（可用
  `super().describe_output(output)` 回落默认行为），例如输出类节点仅显示
  execute 附到 `MultiOutput.metadata` 的关键信息（见 `export_nodes.py`）。
- 禁止把节点特例写回 `media/media_info.py` 的中央函数（曾以
  `EXPORT_KIND` 类属性在 `describe_output` 内 if 分派，节点多样化后不可扩展，
  已改为继承实现，见 关键 ADR-0130）。
- 类方法约束：元数据探测在工作线程进行且只持有**节点类**（`worker` 传
  `step[1]`），覆写不能依赖实例状态。
