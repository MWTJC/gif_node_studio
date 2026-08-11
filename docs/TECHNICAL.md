# Anime GIF Node Studio — 技术说明与复盘文档

> 本文档面向后续开发/复盘：记录当前架构、设计决策、关键修正及其动机、已知限制与改进方向。
> 最后更新：新增「RGBA 通道合并」节点（与通道分离互逆，透明度可空）；图片1:1分辨率查看新增「透明背景」勾选框（绿幕/品红，设置中可选）；自动模式遇节点报错不再弹窗、不再关闭自动模式（报错由底部状态栏显示）（详见 §10 第 50 条）。

---

## 1. 项目概览

- 用途：面向动漫/视频片段的节点式 GIF 制作器。
- 技术栈：PySide6 + NodeGraphQt 0.6.44 + PyAV + Pillow + Wand（ImageMagick 动态库，不再依赖 `magick.exe` CLI）。
- 中间帧始终为 RGBA PNG；GIF 只在最终导出时量化（避免把 GIF 当中间格式导致反复量化与透明度损失）。
- 运行：`uv run anime-gif-node-studio`（需 ImageMagick 7 运行时：MagickWand/MagickCore DLL + modules + 配置 XML；见 §13 打包清单）。
- 模块（`src/anime_gif_node_studio/`）：
  - `domain.py` — 领域模型（`MediaManifest` / `SequenceArtifact` / `CropSpec`）。
  - `options.py` — **参数选项唯一源头**（`ChoiceOption` / `ChoiceGroup`）：把
    choice 参数的三元组「显示标签 / 机器键 / 实际传参值」绑定为一个对象，
    派生 `labels` / `keys` / `values` / 默认值；`RESAMPLE`、`SCALE_STRATEGY`、
    `COLOR_REDUCE_ALGORITHM`、`DITHER` 四个选项组定义于此（详见 §10 第 51 条）。
  - `backend.py` — `MediaBackend`：首帧提取、裁剪预览、**流式**格式化解码（视频 seek+早停+逐帧写盘）、颜色处理、Wand GIF/PNG 导出、**并行逐帧 PNG 导出**（`PNG_EXPORT_WORKERS`，见 §10 第 43 条）、缓存管理；所有长操作经 `progress_callback` 上报进度。
  - `imagemagick.py` — ImageMagick 运行时探测与环境变量注入（仅 Wand：定位 DLL 目录并验证可用性，不派生 CLI）。
  - `media_info.py` — 输出元数据描述（GIF 探测、视频探测、格式化显示）；截取换算用探测（`video_duration_seconds` / `source_frame_count`）。
  - `nodes.py` — 全部具体节点类 + 唯一注册表 `NODE_CLASSES` + 派生目录函数。
  - `node_base.py` — 领域无关 UI 基座：`StudioNode`、`StudioNodeItem`、`ParameterPanel`、`EmbeddedPanelWidget` 等。
  - `ui.py` — 主窗口、节点库、执行计划、预览/元数据绑定、预设存取。
  - `worker.py` — 工作线程执行器（`ExecutionWorker` / `_Runner`），并在每个节点执行处写 loguru 日志（开始/完成/失败，含 kind 与参数）。
  - `paths.py` / `logging_setup.py` — 软件根目录解析（开发=项目根，打包=exe 目录）与 loguru 文件日志初始化（`logs/app.log`，1 MB 覆盖、只保留最新一份）。
  - `settings_manager.py` — 设置管理器（QSettings，软件根目录 `settings.ini`）、主题/连线/网格应用函数与设置对话框（`SettingsDialog`）；
    设置项以 `SettingGroup`（`SettingOption`：显示标签/存储值/运行时载荷）为**唯一源头**，
    `THEME` / `ALPHA_BG` 两组定义于此，下拉选项、合法取值、默认值、apply 载荷均由组派生（§10 第 51 条）。
  - `executors.py` — `execute_node(kind, ...)` 兼容边界（当前无调用方，保留给持久化 kind 场景）。
  - `engine.py` — 框架无关的 `ExecutionGraph`/`RuntimeNode`，**当前无任何模块引用**（历史遗留，见 §11）。
  - `sequence.py` — 文件名连续数字序列发现。

---

## 2. 架构分层

| 层 | 模块 | 职责 |
|---|---|---|
| 领域模型 | `domain.py` | 不可变清单/产物描述符 |
| 图语义/执行 | `ui.py` 内建计划 + `worker.py` | 脏传播、拓扑执行、工作线程 |
| 媒体后端 | `backend.py` / `imagemagick.py` / `media_info.py` | 解码、变换、编码、探测 |
| UI 适配 | `node_base.py` / `ui.py` | 节点图形、参数面板、预览、事件分发 |

原则：媒体命令、图遍历、预设序列化不放入 UI 回调；工作线程只调用**类级** `execute`（不触碰 Qt/NodeGraphQt 节点对象），产物回传 UI 线程应用。

---

## 3. 节点体系约定（用户强制，与 GnssUAVApp `TestModuleLib` 一致）

### 3.1 构造注入声明（`TestModule` / `GBT43504_2023.py` 模式）

- 每个具体节点类在**自身的无参 `__init__`** 中，把完整声明通过
  `super().__init__(definition=NodeDefinition(...), help=...)` 传给基类 `StudioNode`，
  等价于 `TestModule` 的 `super().__init__(test_type=..., name=..., ...)`。
- `StudioNode.__init__(self, definition, *, help="")` 把声明存入 `self.definition`，并
  `self.NODE_NAME = definition.title`（实例遮蔽类属性，使新创建节点按声明标题命名）。
- 声明只存在于实例上（`self.definition`），**不得**放模块级全局变量，也不得拆成平行类属性。

### 3.2 允许保留的类属性（仅限框架契约或单类执行常量）

- `NODE_NAME` — NodeGraphQt 注册索引与 Tab 搜索按类级读取（`NodeItem` 注册必需）。
- `MEDIA_KIND`（输入族）/ `CHANNEL`（颜色族）— 被共享的 `classmethod execute` 读取的每类执行常量。
- `EXPORT_KIND` / `CACHE_FILENAME`（导出终端节点）— ui.py 按类属性派生导出按钮
  分派与固定缓存保留，不再平行维护 kind 字符串集合/缓存文件名常量（§10 第 51 条）。
- `PORT_COLORS` / `__identifier__` — 家族共享常量。

### 3.3 注册表与目录派生

- 唯一有序注册表：`NODE_CLASSES`（当前 25 个具体类）。
- 由于声明只在实例上，目录按 `TestModuleLib.get_all_test()` 的方式**实例化每个类一次**并记忆化
  （`_definitions_by_class()`），再派生：
  - `node_definitions()` — 目录（类别分组、按钮标题）；
  - `node_class_by_kind(kind)` — kind → 类（`create_node` 用）；
  - `definition_by_kind(kind)` — kind → 定义。
- 实测：目录构建（实例化 22 个节点）约 **57 ms**，缓存后 kind 查找约 **4 µs**；
  目录只在 QApplication 存在时调用（运行时安全）。
- 禁止平行注册表（`NODE_DEFINITIONS` / `NODE_TYPES_BY_KIND` / `NODE_HELP` 等历史形态已移除）。

### 3.4 族基类

- `InputNode` / `ManifestNode` / `SequenceNode` / `ColorAdjustmentNode` 只拥有共享行为
  （源解析、必填输入校验 `require_input`/`manifest`/`sequence`、通道类执行），无自身 `__init__`。

---

## 4. 数据模型

### 4.1 `MediaManifest`（不可变 dataclass）

```python
MediaManifest(
    kind: MediaKind,            # VIDEO / STATIC_SEQUENCE / ANIMATED_IMAGE
    sources: tuple[str, ...],   # 源路径（序列为有序帧路径）
    start: float|int|None,      # 截取起点（time: 秒；frame: 帧号）
    end: float|int|None,        # 截取终点（0/None 表示开放）
    crop: CropSpec,             # 归一化裁剪（默认恒等 (0,0,1,1)）
    scale_percent: int,         # 解码分辨率百分比（仅格式化节点设置）
    range_mode: str,            # "time" / "frame"
    preview: str|None,          # 代表性预览图路径（首帧，输入节点物化）
)
```

校验：`end <= start` 抛错（截取串行合成后若窗口异常，会在 `replace` 时得到清晰报错）。

### 4.2 `SequenceArtifact`（格式化解码产物）

`frames: tuple[str,...]`、`width`、`height`、`has_alpha`、`cache_dir`。
**不携带帧率/帧速信息**（用户需求，见 §10 第 36 条）：需要帧率工作的节点
（GIF 合成、抽帧）均由用户把帧速作为参数输入。

### 4.3 `CropSpec.compose(inner)`

两个归一化裁剪合成（先应用 `self`，再在其区域内应用 `inner`）为一个等效规格：

```
left   = self.left   + inner.left   * (self.right - self.left)
top    = self.top    + inner.top    * (self.bottom - self.top)
right  = self.left   + inner.right  * (self.right - self.left)
bottom = self.top    + inner.bottom * (self.bottom - self.top)
```

---

## 5. 预览机制（清单携带预览图）

### 5.1 输入节点：默认首帧预览

- `InputNode.execute` 调用 `backend.extract_first_frame(manifest)` 并把结果写入 `manifest.preview`：
  - `STATIC_SEQUENCE` → 直接引用 `sources[0]`（本身即图像）；
  - `ANIMATED_IMAGE` → PIL 取第 0 帧保存 RGBA PNG；
  - `VIDEO` → PyAV 解码第一帧保存 PNG。
- 预览图写入**该节点自己的缓存目录**（`backend.for_node(node_id)`）；清缓存后重跑即重建。

### 5.2 裁剪节点：预览链式处理

- `CropNode.execute` 调用 `backend.crop_preview(manifest, own)`：
  以 `manifest.preview`（若无则回退 `extract_first_frame`）为源，按自身裁剪参数生成处理示意图，
  并把结果写回 `manifest.preview`。因此「输入→裁剪→裁剪」时，第二个裁剪的预览基于第一个裁剪的预览（数据级累积）。
- **可视化裁剪（2026-08）**：`CropNode.create_panel()` 返回 `ParameterPanel(..., crop_overlay=True)`，
  预览区为 `CropOverlayWidget`（`node_base.py`）——在源图上绘制四条红色裁剪线
  （框外压暗即被裁部分，含三分构图辅助线与四角手柄），支持鼠标拖边/拖角/框内平移，
  越界自动钳制（保证左<右、上<下，最小约 2px，杜绝非法 `CropSpec`）；
  拖拽实时发 `values_changed`（归一化）→ 面板 `changed`（百分比）→ 参数/自动运行（限频 1/3s）；
  面板「结果」缩略图（96×96）按当前参数**实时裁剪源图**（不依赖运行）。
- overlay 的源图 = 上游清单预览（未应用本节点裁剪）：`ui.preview_path_for_node` 对
  `kind=="crop"` 优先返回 `_crop_overlay_source`（上游输出清单的 `manifest.preview`，
  链式语义一致：第二个裁剪的红框画在第一个裁剪的结果上）；无上游时回退自身输出预览。
- **拖拽撤销折叠**：`MainWindow._param_gesture_*` 用 `graph.begin_undo/end_undo` 把
  滑条/裁剪的整个拖拽手势折叠为**一条**撤销记录；宏在首次真实变化时才开启
  （保证宏内第一条 `PropertyChangedCmd` 记录手势前的值），空手势（按下未拖动）
  不产生任何撤销记录。

### 5.3 帧滑动预览（格式化 / 序列往复 / 颜色深度 / 抽帧节点）

- `FormatNode`、`PingPongNode`（序列倒带）、`DitherNode`、`SamplingNode` 的 `create_panel()`
  返回 `ParameterPanel(..., scrub_frames=True)`，
  预览区下方有帧滑条 + 「帧 i/N」标签；无输出时禁用。
- UI 在步骤成功/单节点成功后，若结果为 `SequenceArtifact`，
  调用 `panel.set_sequence_frames(result.frames)` 喂入帧路径；拖动滑条即时切换预览帧。

### 5.4 UI 预览路径优先级（`ui.preview_path_for_node`）

```
node.preview_output（GIF 导出专用预览） → SequenceArtifact.frames[0] → MediaManifest.preview → MediaManifest.sources[0] → Path(.gif)
```

- 预览框固定为 **200×200（1:1）**，不随预览内容变化；显示内容大于预览框时保持纵横比缩小显示，小于等于预览框时原尺寸显示（`ParameterPanel._fit_preview_size`）。
  两个例外：**图片1:1分辨率查看**（`res1to1_view`）与 **GIF 合成节点**（`gif_export`）通过
  `ParameterPanel(..., preview_1to1=True)` 按素材原始像素尺寸显示（GIF 合成产物
  `preview.gif` 的预览框 = 动画画布尺寸，不缩放；见 §10 第 40 条）。

### 5.5 截取节点：起始帧预览

- `TimeTrimNode` / `FrameTrimNode` 运行后（**无需下游格式化**），`backend.extract_start_frame(manifest)`
  物化截取起点帧并写入 `manifest.preview`，预览框直接显示起点帧：
  - time 模式（视频）→ PyAV seek 到起点秒解码；
  - frame 模式：静态序列直接引用 `sources[index]`；GIF 用 PIL `seek(index)`；
    视频按帧号换算秒后 seek 解码。
- 尽力而为：提取失败返回 `None`，保留上游预览不中断运行。
- 语义一致性：下游裁剪节点会基于该起点帧做链式预览，与解码范围一致。

### 5.6 gif 输入节点：自身预览框直接播放 gif

- `manifest.preview` 仍为首帧静态 PNG（供下游裁剪示意/格式化前预览）；
- 但 `ui.preview_path_for_node` 对 `gif_input` 节点特判：其**自身预览框**直接显示源 gif
  （`QMovie` 播放动画），而非首帧静态图。源 gif 是用户文件，不参与缓存清理。

---

## 6. 规格合成语义（重要修正）

### 6.1 问题背景（已修复）

「视频输入 → 画面裁剪 → 画面裁剪 → 格式化」时：
- 第二个裁剪的**预览**正确（基于第一个裁剪的预览图，数据级累积）；
- 但**格式化输出**只有第二个裁剪生效——因为裁剪节点把 `manifest.crop` **替换**成自身规格，
  而解码只应用清单里的一份规格。

### 6.2 修复原则

**凡在清单上携带归一化规格的变换节点，链式时必须与上游规格“合成”，而不是“替换”**，
否则预览（数据级累积）与解码（对原始源应用单份规格）必然分叉。

- `CropNode`：`effective = manifest.crop.compose(own)`，写入 `manifest.crop`；预览应用 `own`（叠加在已裁剪的预览图上），两者结果一致。
- `TimeTrimNode` / `FrameTrimNode`：参数为「**slider 起点百分比** + **数值持续时长**」
  （时间截取=持续秒数 float，帧位截取=持续帧数 int，`ParamDefinition.widget="spin"` 生成纯数值框）；
  执行时 `start = 起点% × 源总时长/总帧数`、`end = start + 持续`；**全部规格叠加生效**。
- **截取串行合成（`compose_trim`，与 `CropSpec.compose` 同语义）**：每个截取节点的
  「开始 %」是**相对前级截取窗口**的长度百分比，`duration` 是相对该窗口的持续长度
  （秒 / 帧数）——后级基于前级的结果进一步截取（如多个画面裁剪节点叠加实现更精细的
  裁剪），**不是取交集**。合成结果为**源坐标系**的单份绝对窗口，覆写
  `(range_mode, start, end)`：
  - 上游未截取（`start`/`end` 均为 `None`）：以源全长为窗口（首个截取节点行为不变）；
  - 同模式：`start = 上游起点 + 百分比 × 上游长度`，`end = start + duration`；
  - 跨模式（time↔frame，仅视频）：按 `fps ≈ 总帧数/总时长` 换算窗口边界后同样串行合成，
    帧窗口取「上游窗口内首帧 + 百分比 × 窗口帧数」，时间窗口取「上游窗口起始秒 + 百分比 × 窗口秒数」；
  - **窗口钳制（用户需求修正）**：后级最多只能处理前级交给它的窗口——合成结果的
    `end` 按上游窗口终点钳制（`min(end, 上游窗口终点)`），因此
    「帧位截取1(50%,30帧) → 帧位截取2(0%,50帧)」的结果是前级的 30 帧，
    而非按源坐标系外扩的 50 帧（修复前格式化产物为 50 帧）；
  - 窗口为空（长度 ≤ 0）或缺少探测数据时抛出清晰中文错误；
  - 后级结果不再超出源末尾（各层窗口均被钳制到上游边界，最上游以源为界）。
  同一节点重复运行只会用当前参数重新合成（其输入是上游清单的合成窗口，不含自身旧结果）。

### 6.3 验证

- 两次右半裁剪（40×20 源）：预览 10×20、`manifest.crop.right == 0.25`、格式化产物 10×20 —— 三者一致。
- 跨模式截取（2s@10fps 视频）：时间截取 [0.5s, 2.0s] → 帧位截取 40%+2 帧 → 帧窗口
  [11, 13)（相对时间窗帧 5..19 取 40% 起点 = 帧 11）、格式化产物恰 2 帧（后级基于前级结果进一步截取）。
- 窗口钳制（100 帧静态序列）：帧位截取 50%+30 帧 → 帧位截取 0%+50 帧 → 合成窗口
  [50, 80)（终点 100 被钳制到前级终点 80）、格式化产物恰 30 帧（而非 50 帧）。
- 回归测试：`test_chained_crops_compose_in_manifest`、`test_same_mode_trims_compose`、
  `test_cross_mode_trims_compose_on_video`、`test_cross_mode_trims_reverse_order_composes`、
  `test_trim_chain_uses_relative_percent`、`test_frame_trim_chain_clamped_to_upstream_window`。

---

## 7. NodeGraphQt 显示层修复（`StudioNodeItem`）

两处 0.6.44 默认布局缺陷，通过**继承**修复：`BaseNode.__init__(qgraphics_item=...)` 是官方扩展点，
`StudioNode.__init__` 传入 `StudioNodeItem(NodeItem)` 子类，无需 monkeypatch。

### 7.1 节点宽度被标题撑大（已修复）

- 原公式：`width = port_width + max(标题宽, 端口标签宽) + padding + widget宽`
  —— 标题宽度被**无条件累加**，每多一个字节点等宽变宽；0.6.44 全库无文字省略机制。
- 修复公式：`width = port_width + max(标题宽, 端口标签宽 + widget宽) + padding`
  —— 标题只在比整体内容更宽时才撑大节点；标题比内容短时节点宽由内容决定，标题居中且余量充足。
- 实测：修复前「视频输入」421 px /「静态图片序列输入」469 px（Δ=标题差 48）；
  修复后两者均 365 px；超长标题（356 px）节点 403 px（标题比内容宽时才增长，且完整显示）。

### 7.2 单侧端口节点 widget 不居中（已修复）

- 原 `_align_widgets_horizontal`：仅输出 → 贴左（`rect.left()+10`）；仅输入 → 贴右；双侧 → 居中。
- 修复：无条件 `x = rect.center().x() - widget宽/2` 且 `setTitleAlign('center')`。
- 实测：修复前 输出型 −53.5 px、输入型 +53.5 px；修复后均为 0。

### 7.3 已知边界

- NodeGraphQt 的 `PropertyChangedCmd` 对非自定义属性 `name` 不触发 `draw_node`，
  因此**重命名不会重新布局节点尺寸**（尺寸在创建时定型）——属于库行为，当前接受。
- **参数撤销不刷新面板控件**：`PropertyChangedCmd` 撤销/重做只写模型属性
  （`model.set_property`），不回调 `EmbeddedPanelWidget.set_value`，因此撤销滑条/裁剪
  拖拽后，滑条位置与裁剪红框仍停留在撤销前状态（`node.params` 亦不回滚，仅在下次
  参数变化/克隆/读预设时重新同步）——既有行为，接受。

---

## 8. 元数据展示规则（`media_info.describe_output`）

- `MediaManifest`：`媒体类型`、`源文件数`；
  源探测按后缀分派：
  - `.gif` → `probe_gif`（帧数、总时长、帧时间、循环、**颜色板颜色数**等）：优先走 `_gif_parse` 轻量解析器
    （直接扫描 GIF 块结构：GCE 延迟、图像描述符计数、NETSCAPE 循环、全局/局部颜色表大小，**不解码像素**，
    大 GIF 也不卡顿）；解析失败回退 PIL 逐帧迭代。
    - 颜色板颜色数 = 全局颜色表条目数（无全局表时取各帧局部颜色表最大值），如实反映文件中声明的调色板大小；
    - 帧时间不恒定时，按**从小到大列举（去重）**显示，例如 `40 ms、80 ms、120 ms`；恒定时仍为单值。
  - 视频后缀（mp4/mkv/mov/webm/avi/...）→ `probe_video`：**总时长**（`h:mm:ss` / `m:ss` / `s`）与**帧率**（PyAV `average_rate`/`base_rate`）；
  - 其它 → 文件名 + 文件大小。
- 元数据探测（含大 GIF 的 `probe_gif`）在**工作线程**内完成（`worker._run`/`_run_steps`），
  不阻塞 UI，且计入该步骤「上次运行耗时」。
- `SequenceArtifact`：帧数、尺寸、是否含透明通道（**不含帧率**，见 §10 第 36 条）。

---

## 9. 执行链路

1. UI 线程构建**纯执行计划**：`(node_id, 具体类, params, upstream 引用)`（`ui._execution_plan`）。
2. `ExecutionWorker.submit_steps` 在工作线程按序执行 `具体类.execute(inputs, params, backend.for_node(node_id))`；执行期间 `backend` 通过注入的 `progress_callback` 把 `(fraction, label)` 经 `progress` 信号上报 UI。
3. 每步发出 `step_started` / `step_succeeded`，UI 线程立即应用产物、`show_preview`、`set_sequence_frames`、状态与耗时；节点库底部共用进度条由 `progress` 信号驱动（fraction 为 `None` 时显示不确定进度）。
   - 输出元数据（`describe_output`，可能探测大 GIF）在**工作线程**计算并随 `TimedResult.metadata` 返回，
     不阻塞 UI，且计入该步骤「上次运行耗时」。
4. 脏传播：参数/连线变化 → 下游全部 `dirty`；`run_to` 只跑脏祖先；`run_from` 跑脏链路。
   - **手动运行**（节点面板 ▶ 按钮）：`run_to(node, clear_preview=True)`，提交前先清空执行链上各节点预览框；
   - **自动模式**（工具栏「自动」）：仅执行到**用户当前调整的节点**为止（不再联动下游）；全局限频每秒最多 3 次（挂起队列 + 单次 QTimer）；**节点报错时不弹窗警告、不关闭自动模式**——错误由底部状态栏显示，节点面板标记 error（用户需求，§10 第 50 条）；
   - **手动启用自动模式时**：立即把全部脏节点的链末端排队执行（启动即开始自动运行）；
   - **删除已连接节点时**：执行链中任何脏节点声明了输入端口却无连线则跳过本次自动运行（不报「节点无输入」），重新连线后自动恢复。
5. 失败：`failed` 信号 + 状态置 `error`；不清除上次成功产物；自动模式下报错不弹窗、不关闭自动模式（报错由底部状态栏显示），手动运行仍弹窗（§10 第 50 条）。
6. **重跑清理旧缓存**：节点由脏状态重新运行时，`_execute_step` 在执行前快照该节点工作区顶层条目
   （`backend.snapshot_workspace`），执行成功后删除快照中的旧产物（`backend.clear_previous_run`，
   尽力而为、删除失败不中断运行），仅保留被本次运行原地覆盖的固定文件（gif_export 的 `preview.gif`）；
   新产物均为随机 job 目录，不会与旧缓存冲突。失败时旧缓存保留（上次成功产物仍可显示）。

---

## 10. 关键决策记录（复盘时间线）

1. **节点声明改为 TestModule 式构造注入**：从模块级共享端口常量 `M`/`S` 与平行注册表
   （`NODE_DEFINITIONS`、`NODE_CLASSES_BY_KIND`、`CATEGORY_COLORS`、`PORT_NAMES` 等）
   收敛为「每类自持声明 + 单一 `NODE_CLASSES` + 记忆化实例化派生目录」。
2. **采样帧率独立为「抽帧」节点（2026-08 调整）**：`MediaManifest` 不再携带
   `sample_fps` 字段；格式化节点只负责解码物化，**输出帧率 = 源原生帧率**
   （视频=流帧率、GIF=帧时间中位数换算、静态序列=默认 12），不再抽样；
   帧率转换由新增的「抽帧」节点（`sampling`，序列→序列）承担：用户输入
   「定义帧速」与「输出帧速」（int），按比值（间隔 = 定义/输出）目标帧驱动
   取帧（如 30→12 间隔 2.5：源 0、2、5、8…），输出产物帧率 = 输出帧速；
   输出帧速 ≥ 定义帧速时不抽帧（不插值放大）。
   （注：本条的「产物携带帧率」部分已由 §10 第 36 条废止——序列产物不再携带帧率。）
3. **截取节点拆分**：`TrimNode(kind="trim")` → `TimeTrimNode(kind="time_trim")` +
   `FrameTrimNode(kind="frame_trim")`；时间截取仅接受视频，否则抛错。
4. **清单携带预览图**：输入节点默认物化首帧 → `manifest.preview`，供下游裁剪示意与 UI 预览使用。
5. **裁剪规格合成**：修复链式裁剪「预览正确、解码只应用最后一个」的不一致（§6）。
6. **NodeGraphQt 显示修复**：`StudioNodeItem` 修正标题撑宽与单侧 widget 不居中（§7）。
7. **端口类型校验与自动模式调整**：连线建立后按 `PortDefinition.type` 校验（MANIFEST/SEQUENCE），不符立即撤销连线并弹「非法连接」；执行计划构建时再次校验，端口类型不符直接以明确原因拒绝运行（兼容旧预设加载的非法连线）；预览框固定 1:1 只缩不放；自动模式改为执行到当前调整节点、3 次/秒限频、报错自动关闭。
8. **截取百分比化与面板增强**：时间/帧位截取参数改为百分比 slider（0–100%），执行时按源总时长/总帧数换算为绝对秒/帧号（`video_duration_seconds` / `source_frame_count`），同模式链式合成仍取交集；序列往复节点增加帧滑条预览（同格式化）；gif 合成节点的「输出 GIF」路径参数行移到「导出到指定路径」按钮上方；自动模式手动启用时立即运行全部脏节点，删除已连接节点后自动跳过无输入节点、重新连线恢复。
9. **GIF 后端 Wand 化**：移除 `magick.exe` 子进程，GIF 解包与导出全部走 Wand（ctypes 绑定 MagickWand/MagickCore DLL）。导出流程 = 逐帧载入（缩放/dispose）→ `MagickQuantizeImages` 共享调色板量化（wand 高层 `quantize` 只作用当前帧，故直接调用序列版 API）→ `coalesce` → `optimize_layers` → 重设帧延迟 → 保存。
10. **视频流式解码**：`_decode_av` 整段解码并常驻内存 → `_format_video` seek 到窗口起点、解码到窗口终点即停、逐帧 reformat（swscale 缩放+RGBA）+ 裁剪 + 写盘即弃，内存峰值由「全部帧 × RGBA」降为「单帧」，且只解码窗口内帧；帧位截取用 PTS 推算全局帧号。
11. **节点执行进度**：worker 新增 `progress(request_id, fraction, label)` 信号；`MediaBackend` 持有 `progress_callback`，`for_node` 透传；左侧节点库底部共用一根 QProgressBar（运行行为决定同一时刻只执行一个节点）。
12. **移除 Wand 进度监视器（关键修复）**：`MagickSetImageProgressMonitor` 与 wand/ImageMagick 组合实测产生**随机性原生崩溃**（access violation / illegal instruction，进程内偶发、崩溃地址随机），导致格式化节点解包 GIF 失败（用户报告的「无法正常解包 gif」根因之一）。GIF 解码/导出路径全部移除监视器，进度改为逐帧/逐阶段显式上报（coalesce/量化/优化期间为不确定进度）。`configure_imagemagick` 同时改为**进程级幂等**（每进程只配置一次）——重复调用会反复改写环境变量（PATH 重复前置、MAGICK_* 重指向），实测同样会破坏已加载的 wand。
    - 教训：移除监视器时**不得**连带删除模块级 `import ctypes`——`_wand_quantize_all` 的 `MagickQuantizeImages` argtypes/restype 设置仍依赖它，删掉会让 gif 合成节点报 `NameError: name 'ctypes' is not defined`（已由 `test_gif_export_full_chain` 回归测试覆盖）。
13. **GIF 解包 alpha 修复**：逐帧导出时不得设置 `alpha_channel = True`——实测会把整帧 alpha 清零（无 disposal 的 GIF 全帧透明、disposal=2 的 GIF 首帧透明），coalesce 后的帧已自带正确 alpha 掩码，直接 PNG 导出即可。
14. **GIF 元数据快速探测**：`_gif_parse` 直接扫描 GIF 块结构（GCE 延迟、图像描述符计数、NETSCAPE 循环）统计帧数/时长/循环，不解码像素；`probe_gif` 与 `source_frame_count` 优先走它，失败回退 PIL。大 GIF 元数据探测从「解码全部帧」降为「扫字节」，并移入工作线程计入运行耗时（修复「读大 GIF 元数据卡死、耗时不含」）。
15. **截取参数改起点% + 持续时长**：`start`（0–100% slider）+ `duration`（持续秒数 float / 持续帧数 int），执行时 `end = start + duration`，同模式合成仍取交集；运行后物化起点帧预览（§5.5）。
16. **重跑清理旧缓存**：节点由脏状态重跑成功后删除上一次运行留下的缓存（§9 第 6 条），避免缓存目录无限累积。
17. **仿色节点（序列→序列）+ GIF 合成节点精简 + GIF 元数据增强**（用户设计决策）：
    - 「GIF 仿色控制」重构为**独立处理节点**「仿色节点」（`dither`，序列→序列，`backend.ordered_dither_sequence`）：
      逐帧 `MagickOrderedDitherImage`（channel="rgb"，Alpha 保留）。参数：
      「仿色方式」下拉 = ImageMagick 官方 thresholds.xml 全部 19 种阈值图 + 应用自带
      `data/thresholds.xml` 自定义映射（用户已添加 diag5x5、hlines2x2、hlines2x2a、hlines12x4，
      `custom_threshold_maps()` 动态解析，改文件即生效）；
      「均匀色阶（Posterization Levels）」下拉 = [2、6、8,8,4、13]，与阈值图组合为
      `map,levels` 调用（等价 CLI `-ordered-dither 图,级别`；8,8,4 = R8/G8/B4 332 均匀立方体）；
      「web安全颜色板」勾选 = 仿色后逐帧 remap 到 216 色板。已移除：帧速、均匀色彩、
      帧/透明优化、手动导出 GIF。
    - **gif 合成节点精简**：仅保留帧速、尺寸 %、帧/透明优化；删除路径输入框（颜色数与
      半调参数一并移除，共享调色板量化固定 256 色 + FloydSteinberg——对已 ≤256 色的上游
      序列误差为零、不破坏仿色节点成果，对未仿色的原图保持平滑）。执行始终写入节点
      工作区固定缓存 `preview.gif`（`_execute_step` 清理旧缓存时保留该文件）；「导出…」
      按钮弹保存框（默认 `output.gif`）把缓存 GIF 直接复制到用户路径，未运行/有未运行修改
      时提示先运行。`ui._execution_plan` 的 preview_target 路径覆写机制随路径参数一起移除。
    - **diag5x5 自定义阈值图**：官方 thresholds.xml 不含 diag 系列（7.1.1/7.1.2 均无，仅见于
      ImageMagick Examples 文档作者本地配置），因此应用自带 `src/anime_gif_node_studio/data/thresholds.xml`
      注册自定义映射，`configure_imagemagick` 恒把该目录前置到 `MAGICK_CONFIGURE_PATH`；
      MagickCore 的 `GetThresholdMap` 会遍历配置路径中的全部 thresholds.xml，不会遮蔽安装目录的内建映射。
    - **GIF 元数据增强**：`_gif_parse` 新增全局/局部颜色表大小解析，`probe_gif` 显示
      「颜色板颜色数」；「帧时间」不恒定时按从小到大列举（去重）。
      `probe_gif` 的颜色板条目数与调色板查看节点**同源**（`gif_palette_entries`）：
      全局颜色表存在且非退化（≥2 种不同条目）时用全局表，否则回退局部表并集——保证两者永远一致。
18. **仿色节点恢复「颜色数」参数 + 「分析」类别分析节点**（用户设计决策）：
    - 仿色节点参数恢复为 map（阈值图）/ levels（均匀色阶）/ **colors（颜色数）** / web_safe：
      `backend.ordered_dither_sequence` 在逐帧有序仿色后，对整条序列做
      `MagickQuantizeImages` **共享调色板**量化到 colors（NoDither，有序仿色即仿色不再扩散；
      颜色数不超过上限时无操作），再逐帧导出 PNG。
    - 新增 `NodeCategory.ANALYSIS`（「分析」，节点库新分组）与两个无输出端点节点，输入为
      「格式化清单 + 序列图片」双可选端口（按 `isinstance` 识别清单/序列，至少连接其一）：
      * **gif调色板查看**（`palette_view`）：`backend.analysis_palette` 统计像素 RGB 去重
        （GIF 逐帧 / 静态序列逐图 / 视频 PyAV 解码逐帧，`getcolors` C 级速度，早停），
        **颜色数 > 256 直接 raise「不支持」**；`palette_swatch` 绘制 20px 色块色板图
        （含透明时附棋盘格色块），输出 `AnalysisResult(色板图路径, {颜色数, 含透明})`。
      * **图片1:1分辨率查看**（`res1to1_view`）：取序列第 0 帧 / 清单首帧（优先预览图），
        预览框**完全按输入素材原始像素尺寸显示，不缩放、不裁剪**（超大素材会把预览框撑大，
        这是 1:1 查看的语义，画布可平移缩放）；`ParameterPanel(preview_1to1=True)` 是固定
        200×200 预览框约定的按节点例外。
    - `AnalysisResult`（domain.py）为分析节点的输出契约：`describe_output` 合并预览文件信息
      + 附加元数据；`preview_path_for_node` 取 `path` 显示。`describe_output` 同时为图片路径
      （png/jpg/webp/bmp）补充「尺寸」（PIL 头读取，廉价）。
19. **分析节点细化（用户反馈）**：
    - 图片1:1分辨率查看支持 **GIF 动画播放**：GIF 清单输入直接返回源 GIF 路径，
      预览走 QMovie 按原始尺寸 1:1 播放（预览框 = 动画画布尺寸，不缩放）；
      元数据同时显示 probe_gif 的帧数/帧时间/颜色板颜色数。
    - gif调色板查看 **禁用视频**：`analysis_palette` 对 VIDEO 清单直接
      `raise ValueError("不支持视频输入，仅支持图片序列及 GIF")`（端口类型仍为
      MANIFEST，无法在连线层区分子类型，故在运行时拒绝）。
    - 调色板查看改用**与元数据同源的结构解析**（`media_info.gif_palette_entries`）：
      GIF 输入读取颜色表条目（非退化全局表，否则局部表并集，>256 抛「不支持」），
      颜色数 = 条目数，与 `probe_gif` 的「颜色板颜色数」天然一致（实测 yy记录.gif 256 == 256，
      修复了此前「143 色 vs 256 色」的不一致）；序列输入仍统计像素 RGB 去重。
    - **wand 可行性结论**：wand 无法读取 GIF 存储的颜色表（Python 绑定无 colormap API，
      解码后图像不保留色表结构）；`Image.histogram` 统计的是 RGBA 像素组合，既无法得到
      颜色表条目，又会被半透明边缘像素撑爆数量——不能实现本需求的一致性目标，
      故采用结构解析（PIL getcolors 仅用于序列像素统计）。
20. **1:1 查看预览框：完全按素材原始尺寸显示（不缩放）**（用户反馈，big.gif 956×488）：
    原实现 `box = (min(w,480), min(h,480))` 对非方形大 GIF 得到 480×480，而
    `QMovie.setScaledSize` 会**强制**把帧缩放到该尺寸（不保持纵横比），导致动画被
    纵向拉伸变形、预览框被撑成错误尺寸。中间方案为保持纵横比的等比缩小
    （`_fit_1to1_box`，956×488 → 480×245），随后按用户预期收敛为**彻底不缩放**：
    移除 480px 上限与 `_fit_1to1_box`，静态图与 GIF 的 1:1 预览框都直接取素材
    原始像素尺寸（GIF 不调 `setScaledSize`，QMovie 按画布原始尺寸播放）。
    超大素材会把节点预览框撑大——这是 1:1 查看的语义，画布本身可平移缩放。
21. **「停止」按钮（立即终止运行节点）**：`ExecutionWorker` 增加
    `threading.Event` 协作式取消——`cancel()` 置位后，工作线程在**下一个进度检查点**
    （`_Runner.report` 闭包，即后端每次 `self._progress` 上报处）抛出
    `ExecutionCancelled`，`_Runner` 单独捕获并发出 `cancelled` 信号（不进入
    failed 路径）；`submit`/`submit_steps` 每次运行前清除取消标志。顶栏「停止」
    按钮仅在 `worker.busy` 时可用（`started` 信号启用、成功/失败/取消后禁用），
    点击后：置取消标志、关闭自动模式（避免取消后立刻重算）、`_run_cancelled`
    把未完成节点重置回「待运行」（保留上次成功产物，不标错误）；
    `shutdown()` 在忙时先置取消再等待线程退出，避免关闭窗口卡死。
    节点内的「运行」键（`ParameterPanel.run_button`）同样承担停止职责：运行中
    该键显示红色停止图标（`set_run_button_state`，tooltip 变为「停止运行」），
    点击任意节点的运行键即中断当前运行——`_on_node_run_clicked` 在
    `worker.busy` 时调用与顶栏共用的 `_stop_running()`，空闲时走 `run_to`。
    注意：取消是**协作式**的，单次长 C 调用（wand coalesce/量化/优化/保存）内
    无法中断，会在其返回后的下一个检查点生效。
22. **右侧面板 QGroupBox 分割**：`HelpWidget` 的说明文本与输出元数据分别包进
    `QGroupBox("节点说明")` / `QGroupBox("输出元数据")`，标题即分组名；
    顶部保留动态节点名标题。`metadata_title` 标签移除。
23. **hotkeys 由 JSON 改为代码实现**：删除 `hotkeys/hotkeys.json`，不再调用
    `graph.set_context_menu_from_file`；`MainWindow._build_graph_context_menu()`
    用 NodeGraphQt 菜单 API（`get_context_menu("graph")` → `add_menu`/
    `add_command`/`add_separator`）直接构建画布右键菜单，**仅保留 Graph/Nodes/Pipes**
    三个菜单（File/Edit 等不保留），快捷键与功能函数（`hotkey_functions.py`）不变。
24. **顶栏视图/克隆操作**（用户需求）：顶栏新增「克隆」「全选」「适配选中」
    「重置缩放」「连线样式」「背景网格」「下游布局」按钮，均复用
    `hotkey_functions.py` 的 graph 级功能函数：
    - 「连线样式」循环切换 angle → straight → curved（读取 `graph.pipe_style()`，
      写入 `set_pipe_style`）；「背景网格」循环 none → dots → lines（读取
      `graph.scene().grid_mode`）。
    - 「克隆」= `copy_nodes` + `paste_nodes(adjust_graph_style=False)`。**关键修复**：
      NodeGraphQt 的 `paste_nodes`/`duplicate_nodes` 内部走 `add_node` 创建节点，
      **不触发 `node_created` 信号**（只有 `create_node` 触发），且序列化只写入
      模型属性——粘贴节点的 `self.params` 与面板控件仍是**默认值**（与模型属性
      不一致），这正是「paste 产生的节点不具有正常的功能」的根因（面板不进
      `self.panels`、changed/run/export 回调未连接）。`clone_selection` 在粘贴后
      手动执行与 `load_preset` 相同的同步：`node.params = {k: get_property(k) ...}`
      → `panel.set_values` → `_bind_node`，克隆节点即功能完整（可运行/导出/联动
      自动模式），参数与源节点一致、状态为脏、位置相对光标。
25. **节点说明面板悬停预览**（用户需求）：节点库按钮改为 `LibraryButton`
    （`QPushButton` 子类，`enterEvent`/`leaveEvent` 发 `hover_entered`/`hover_left`
    信号）；右侧 `HelpWidget` 新增 `show_definition`（显示类型说明，无输出元数据）
    与 `show_default`。说明面板刷新优先级：**悬停的节点库按钮 > 当前选中节点 >
    默认文案**（`MainWindow._refresh_help`）；`node_selection_changed` 负责清空
    选择（点击空白/删除）时归零选中跟踪。创建节点后 `create_node` 直接
    `_refresh_help()`，无需点击节点即可看到说明。节点帮助文本经
    `nodes.node_help_by_kind(kind)` 记忆化解析（与 `_definitions_by_class` 共用
    同一份实例化，不重复建节点）。
26. **自动模式：数值输入组件编辑期间不运行**（用户需求）：全部
    spinbox/doublebox（`SliderSpinBox.spin`、`widget="spin"` 纯数值框、无范围
    回退框）设置 `setKeyboardTracking(False)` —— 键盘逐键输入不再即时触发
    `valueChanged`，只有**提交**（Enter/焦点离开）才发值 → `panel.changed` →
    `_params_changed` → 自动运行。滑动条拖拽不受影响（QSlider 即时发值，拖拽
    不是键盘输入）。路径输入框（QLineEdit）本就 `editingFinished` 提交，天然满足。
    实测验证（离屏 QTest 键盘投递不可靠，改用组件级等价序列）：键入期间
    `changed` 不发、焦点离开后恰好触发一次且值为提交值。
27. **顶栏撤销/重做与常规快捷键**（用户需求）：顶栏新增「撤销」「重做」按钮，
    直接操作 NodeGraphQt 内置 `graph.undo_stack()`（QUndoStack），可用状态随
    `indexChanged` 更新（无可撤销/重做时禁用）；「保存」绑 `StandardKey.Save`
    （Ctrl+S）、「撤销」绑 `StandardKey.Undo`（Ctrl+Z）、「重做」绑
    `StandardKey.Redo`（Windows 上为 Ctrl+Y）并附 `Ctrl+Shift+Z`。
    - **create_node 居中定位不入撤销栈**：原 `node.set_pos(...)` 会额外压入一条
      pos 属性撤销记录（`set_property('pos', push_undo=True)`），导致第一次撤销
      只把节点移回原位。改为 `set_property("pos", [...], push_undo=False)`
      （`undo_cmd.redo()` 直接生效不入栈），单次撤销即删除刚创建的节点。
    - **撤销/重做安全保护**：运行中（`worker.busy`）拒绝撤销/重做；执行前清空
      自动模式挂起队列，避免引用已删除节点的视图。
    - **选中跟踪清理**：`nodes_deleted` 信号触发时若 `_selected_node` 指向被移除
      节点则归零并刷新说明面板（撤销创建后右侧面板不残留已删除节点）。
    - **销毁保护**：`_update_undo_redo_actions` 捕获 RuntimeError（解释器退出 GC
      期间撤销栈 C++ 对象先被删除时 `indexChanged` 仍会触发）；`closeEvent`
      显式断开 `indexChanged`。
    - **自动模式绑空格键**：用应用级事件过滤器（`MainWindow.eventFilter` 安装在
      `QApplication` 上）拦截 `Key_Space` 切换 `auto_action`，而不是 QAction 快捷键
      —— 后者会劫持输入框内的空格输入（QLineEdit 不会对空格做 ShortcutOverride）；
      过滤器在焦点为 QAbstractSpinBox/QLineEdit/QTextEdit/QPlainTextEdit 时放行给
      输入框，模态对话框（activeModalWidget）或弹出层（activePopupWidget，菜单/
      下拉）打开时同样放行。注：离屏（offscreen）下 QTest 无法触发快捷键映射
      （平台窗口无键盘焦点），快捷键绑定以 `shortcut()`/`trigger()` 断言验证。
28. **截取串行合成（compose_trim）**（用户需求，§6.2）：修复「视频输入 →
    时间截取 → 帧位截取 → 格式化」时只有后级截取生效的问题。语义为**后级基于
    前级截取结果进一步截取**（与 `CropSpec.compose` 一致）：每个截取节点的
    「开始 %」相对前级窗口长度、`duration` 相对该窗口持续长度，合成结果为
    源坐标系的单份绝对窗口并覆写 `(range_mode, start, end)`；跨模式（time↔frame）
    按 `fps ≈ 总帧数/总时长` 换算窗口边界。首个截取节点（上游未截取）行为不变。
29. **loguru 软件日志**（用户需求）：新增 `paths.py`（软件根目录：开发=项目根、
    打包=exe 目录）与 `logging_setup.py`（`setup_logging()` 进程内幂等，文件 sink
    绑定到软件根目录 `logs/app.log`，`rotation="1 MB"` + `retention=1` 实现
    「1 MB 覆盖」、只保留最新一份，`enqueue=True` 保证工作线程日志线程安全）；
    `worker._Runner` 在每个节点执行处写 loguru 日志（节点开始/完成含 kind 与参数、
    耗时；失败走 `logger.exception` 带堆栈；取消为 warning），执行计划开始/完成各一条。
    `app.main()` 与 `MainWindow.__init__` 均调用 `setup_logging()`。
30. **临时缓存目录迁移**（用户需求）：`MainWindow` 默认工作区由
    `~/anime-gif-node-studio/cache` 改为**软件根目录 `cache/`**
    （`app_root_dir() / "cache"`，打包后为 exe 目录下 `cache/`）；状态栏照常显示
    当前临时工作区路径。`logs/`、`cache/` 已加入 `.gitignore`。
31. **背景框（BackdropNode）**（用户需求）：节点库新增「背景」分组与「背景框」
    按钮，创建 NodeGraphQt 内置 `BackdropNode`（分组框，**不是** `StudioNode`：
    不进 `NODE_CLASSES` 注册表/执行链/参数面板，`_bind_node`/克隆/自动模式/预设
    加载等 `isinstance(StudioNode)` 过滤天然跳过它）。要点：
    - **创建覆盖选中节点**：`create_backdrop()` 读取 `graph.selected_nodes()`
      （排除背景框自身），有选中节点时用 `node.view.calc_backdrop_size([n.view ...])`
      计算外扩 40px 的包围矩形作为新背景框尺寸/位置；无选中节点时在画布视口中央
      创建默认尺寸（80×80）。
    - **第一次撤销即删除**：尺寸/位置以 `push_undo=False` 写入（`width`/`height`/`pos`
      三个属性），与 `create_node` 对 `pos` 的处理一致——创建命令是栈上唯一一条，
      撤销直接删除背景框；重做后尺寸/位置从 model 恢复（`PropertyChangedCmd.redo`
      已把值写进 model）。
    - **双击更名**：连接 `graph.node_double_clicked`；`BackdropNodeItem` 的
      `mouseDoubleClickEvent` 恒发该信号（标题/正文任意位置双击皆可，右下角缩放
      手柄双击仍走库内建 auto-resize）。处理器弹 `QInputDialog`，确认后
      `rename_backdrop()`：`node.set_name()`（经 `set_property('name')` 入撤销栈、
      自动唯一化）后手动 `node.view.update()` 刷新标题——`name` 是标准属性，
      `set_property` 不触发 view 重绘，而 backdrop 的 `draw_node()` 是空操作
      （普通节点的标题双击仍是库内建的内联文本编辑，不受影响）。
    - 库内建 `BackdropNodeItem.mousePressEvent` 点击背景框会连带选中框内节点，
      属于库行为；删除背景框只移除框本身（`delete_nodes` 对非 StudioNode 仅做
      缓存目录清理 + 图删除，框内节点保留）；预设保存/读取往返后名称保持。
32. **抽帧节点帧滑条预览**（用户需求）：`SamplingNode.create_panel()` 返回
    `ParameterPanel(..., scrub_frames=True)`，与格式化/序列往复/仿色节点一致——
    运行后拖动滑条逐帧预览抽帧结果（`set_sequence_frames` 已对全部
    `SequenceArtifact` 产物生效）。
33. **截取串行合成窗口钳制**（用户需求）：`compose_trim` 合成结果的终点按
    上游窗口终点钳制（`end = min(end, 上游窗口终点)`，同模式与跨模式均生效），
    即**后级最多只能处理前级交给它的窗口**——「帧位截取1(50%,30帧) →
    帧位截取2(0%,50帧) → 格式化」修复前产物为 50 帧（按源坐标系外扩），
    修复后为前级的 30 帧。原「后级结果可能超出源末尾、解码时自然截断」的
    文档语义随之废弃（各层窗口均被钳制到上游边界，最上游以源为界）。
    `test_same_mode_trims_compose`/`test_cross_mode_trims_reverse_order_composes`
    的越界断言同步更新为钳制后的窗口。
34. **底部状态栏继承重写**（用户需求）：新增 `StatusBar(QStatusBar)` 子类并
    `MainWindow.setStatusBar(StatusBar(self))`（`statusBar()` 返回子类实例）。
    重写 `showMessage`：调用方指定持续时间（`timeout>0`）→ 按原语义显示；
    **未指定持续时间（timeout=0）→ 统一**先亮起消息，再按 3Hz 闪烁 3 下
    （每拍约 167ms，共约 1 秒），随后把**原消息**持续显示 5 秒
    （2026-08 用户需求：不再显示「持续处理」，`HOLD_MS`）后自动清除。
    闪烁用 `QTimer`（interval = 1000/(2×Hz)）逐拍亮/灭实现，新消息到来时
    重置闪烁计数。常量（`FLASH_HZ`/`FLASH_COUNT`/`HOLD_MS`）为类属性，
    便于测试压缩时长。
35. **格式化 PNG 输出改为点击导出弹窗**（用户需求）：`PngExportNode` 移除
    「输出文件夹」路径参数，改为与 gif 合成节点同款交互——运行把帧写入
    本节点工作区固定缓存 `preview_frames/`（重新运行先清空该目录，避免残留
    旧帧；`_execute_step` 清理旧缓存时保留该目录，与 `preview.gif` 并列），
    「导出…」按钮弹保存框（`QFileDialog.getSaveFileName`，默认文件名
    `sequence_` 即导出文件前缀），把缓存帧复制到用户选择的目录，命名为
    `<前缀>0001.png`、`<前缀>0002.png`…（4 位序号）；未运行/有未运行修改时
    提示先运行。导出按钮信号改为 `export_node` 统一出口按 kind 分发
    （`gif_export` → `export_gif`，`png_export` → `export_png`）。
    `backend.export_pngs` 增加 `prefix="frame_"` 参数（默认命名不变）。
36. **序列图片产物不再携带帧率/帧速信息**（用户需求）：`SequenceArtifact`
    移除 `fps` 字段，`describe_output` 的序列元数据不再显示「帧率」。
    帧率只保留在格式化解码内部作窗口换算（视频流帧率 / GIF 帧时间换算 /
    静态序列默认 12），不写入产物；**需要帧率工作的节点均由用户把帧速作为
    参数输入**：
    - gif 合成节点（`gif_export`）：本来就有「帧速」参数；`export_gif` 删除
      `fps or artifact.fps` 产物回退，缺失/非正帧速直接抛错提示设置参数；
    - 抽帧节点（`sampling`）：「定义帧速/输出帧速」参数不变，产物不再重标
      `out_fps`；
    - 其余序列节点（色彩/往复/仿色/PNG 输出）不再透传帧率。
    `test_format_outputs_native_fps` 随需求删除，新增
    `test_sequence_artifact_has_no_fps_field`（字段不存在 + 元数据无「帧率」）。
37. **仿色节点扩展为「颜色深度」节点（PS 式）**（用户设计决策，2026-08）：
    - **背景**：用户希望在节点式工作流里实现 PS「存储为 Web 所用格式」的
      「减低颜色深度算法」（随样性/可感知/可选择/受限/黑白/灰度/Windows/Mac OS）
      与「仿色算法」（图案/扩散/杂色/无仿色）。调研结论：ImageMagick 的
      `MagickQuantizeImages` 的 **colorspace 参数**（等价 CLI `-quantize`）正是
      「降低颜色深度算法」的实现载体——octree 量化在 sRGB 空间 = PS 自适应，
      在 Lab 感知空间 = PS 随样性；「受限(Web)」与 Windows/Mac OS = 逐帧
      `MagickRemapImage` 到**固定色板图像**（216 web-safe / 系统色板 PNG）。
      仿色侧：`DitherMethod` 只有 no/riemersma/floyd_steinberg（扩散系），
      「图案」走 `MagickOrderedDitherImage` 阈值图，「杂色」= 均匀加噪后
      无仿色量化（IM 无 noise DitherMethod，需组合实现）。
      **「可选择 Selective」为 Adobe 私有算法（自适应 + 大面积纯色偏好 +
      web 色保护），ImageMagick 无等价物，按用户指示不实现。**
    - **节点改造**：`DitherNode`（kind 不变 `dither`，NODE_NAME 改为「颜色深度」）
      参数由 map/levels/colors/web_safe 改为：
      `algorithm`（降低颜色深度算法下拉：可感知(自适应)/随样性(感知)/受限(Web)/
      灰度/黑白/Windows/Mac OS）、`colors`（颜色数）、`dither`（仿色算法下拉：
      扩散/无仿色/图案/杂色）、`map`（图案阈值图）、`levels`（均匀色阶）。
      web_safe 独立勾选移除，由「受限(Web)」算法承担（PS 同语义）。
    - **后端**：`ordered_dither_sequence` 重写为 `color_reduce_sequence`：
      逐帧预处理（可选灰度转换/有序仿色/加噪/固定色板 remap，只作用 RGB 保留
      Alpha）→ 调色板策略（octree 路径 `MagickQuantizeImages` 按算法选
      colorspace + 仿色；固定色板路径逐帧 remap，仿色=扩散时 method=
      floyd_steinberg，其余 no）→ 导出 PNG。`_wand_quantize_all` 增加
      `colorspace` 参数（原写死 sRGB 索引 23，现动态取 `COLORSPACE_TYPES`）。
    - **系统色板按 palette PNG 实现**：`data/palettes/windows.png` /
      `macos.png`（256×1 RGB）随程序分发；`system_palette_blob(name)` 优先读
      文件（用户可替换自定义色板），缺失时用内置色表
      （`windows_palette_colors`/`macos_palette_colors`）生成并写盘（自愈）。
      Windows 3.1 色板 = 首 10 系统色 + 216 web + 20 灰阶 + 末 10 系统色
      （含与 web 立方体重复色，remap 只看颜色集合）；Mac OS = 216 web +
      灰/红/绿/蓝各 10 级渐变。均为标准结构的近似，索引位置不保证逐位一致。
    - **范围说明**：`colors` 仅对可感知/随样性/灰度生效；受限(Web) 固定 216 色、
      黑白固定 2 色、Windows/Mac OS 固定 256 色（PS 同类选项同样禁用颜色数）。
      map/levels 仅在仿色算法=图案时生效（2026-08 起对应控件**置灰 disabled**，
      见 §10 第 40 条；此前为面板无条件显隐 + 帮助文本说明）。
    - 测试：`test_dither_node_registered_and_panel`（新参数结构）、
      `test_dither_sequence_reduces_colors`（可感知+图案）、
      `test_dither_sequence_restrictive_web`（受限(Web) → 216 web-safe）、
      `test_dither_sequence_all_maps_and_levels`（官方+自定义阈值图×级别）、
      新增 `test_color_depth_perceptual_reduces_colors`（Lab 量化）、
      `test_color_depth_grayscale_and_bw`（灰度 R==G==B / 黑白 2 色）、
      `test_color_depth_noise_dither`（杂色 ≤32 色 + alpha）、
      `test_color_depth_system_palettes_windows_macos`（输出 ⊆ 色板集合）、
      `test_system_palette_png_files`（PNG 存在/自愈/可替换）。
38. **「调色板先行」修正（已回退，2026-08）**：曾把 `color_reduce_sequence` 改为
    两段式（NoDither 量化定共享调色板 → 提取 affinity → 逐帧 prep+remap 分配），
    使四种仿色下调色板恒等（PS 语义）。实测小颜色数有效，但**大颜色数
    （128/256）下表现劣化**（affinity 提取精度损失、remap 分配不如直接共享
    量化、多一次解码），已整体回退。动机/实现/实证详见
    docs/RESEARCH_PS_COLOR_REDUCTION.md §2。
39. **「取色方式」参数（已回退，2026-08）**：曾新增「取色方式」（octree /
    频次中位切割(PS近似)）——PS Adaptive 为私有「频次+感知加权」选色，IM
    octree 叶均值会丢失小面积醒目色（取色_001.jpg 实测丢失橙色，家族命中
    2/4）；Lab 空间频次中位切割可恢复到 3/4 但**大颜色数下劣化**（16 级桶
    粒度限制多样性），且「可选择 Selective」本就无法复刻，已整体回退。
    详见 docs/RESEARCH_PS_COLOR_REDUCTION.md §3。
40. **序列截取节点 + 三个一般处理节点 + 单图输入 + GIF 合成 1:1 预览 + 颜色深度互斥置灰**（用户需求，2026-08）：
    - **序列截取节点**（`sequence_trim`，序列→序列，一般处理）：用户输入 int 起始帧/结束帧
      （纯数值框 `widget="spin"`，默认 0/0），截取 **[起始帧, 结束帧) 半开区间**；帧滑条预览
      （`scrub_frames=True`，与格式化/抽帧一致）；**数值防呆**在 `backend.trim_sequence` 执行时校验：
      结束帧 ≤ 起始帧、起始帧 ≥ 序列长度、结束帧 > 序列长度均抛清晰中文错误
      （不静默钳制，避免用户误以为截取生效）。
    - **三个一般处理节点**（均序列→序列 + 帧滑条预览）：
      * 二值化（`binarize`）：阈值滑条 0–255（`threshold` int），转灰度后 `< 阈值 → 纯黑、
        `≥ 阈值 → 纯白`（`backend.binarize_sequence`，Alpha 保留）；
      * 灰度化（`grayscale`）：转灰度 R==G==B（`backend.grayscale_sequence`，Alpha 保留）；
      * 对比度调整（`contrast`）：-100..100 百分比（`amount` float，`ImageEnhance.Contrast`，
        `backend.contrast_sequence`，Alpha 保留）。
    - **静态图片序列输入允许单张图片**（用户需求）：`ImageSequenceInputNode.resolve_sources`
      捕获 `discover_numbered_sequence` 的 `ValueError`（文件名不以数字序号结尾）时，
      把所选图片本身作为单帧序列返回——单张非序列图片可正常走格式化/下游节点。
    - **GIF 合成节点预览框 1:1**（用户需求）：`GifExportNode.create_panel()` 改为
      `ParameterPanel(..., export_enabled=True, preview_1to1=True)`，预览框与
      「图片1:1分辨率查看」节点一致——按产物 GIF 原始像素尺寸显示、不缩放
      （`release_preview` 恢复默认 200×200）。
    - **颜色深度节点互斥控件置灰**（用户需求）：`ParamDefinition` 新增
      `enabled_when=(依赖参数名, 允许取值集合)` 声明式互斥规则；`ParameterPanel._wire_enablement`
      监听依赖参数变更并刷新 `setEnabled`（不触发 `changed`/运行）。颜色深度节点：
      `colors` 仅在 可感知(自适应)/随样性(感知)/灰度 时可用；`map`/`levels` 仅在
      仿色算法=图案 时可用，其余情况控件置灰不可调整（PS 同类语义）。
    - **黑白模式输出纯黑白修复**（用户需求）：黑白算法从「灰度后 octree 量化 2 色」
      （叶均值产生非纯黑白灰阶）改为**固定纯黑/纯白色板 remap**
      （`_palette_png_blob([(0,0,0),(255,255,255)])`，仿色=扩散时仍走误差扩散分配），
      输出 RGB ⊆ {(0,0,0),(255,255,255)}。**连带修复固定色板 remap 的 alpha 破坏**
      （`MagickRemapImage` 按 RGBA 全通道最近色匹配，会把半透明/全透明像素吸附为
      **不透明**色板色）：remap 前 `alpha_channel="extract"` 提取掩码、remap 后
      `composite(copy_alpha)` 回填，仅作用于 RGB——受限(Web)/Windows/Mac OS/黑白
      全部受益；灰度帧的 图案/杂色 仿色通道由 `"rgb"` 改为 `"gray"`（灰度帧只有单通道）。
    - 测试：`test_sequence_trim_node_registered_and_panel`、
      `test_sequence_trim_slices_and_validates`、`test_binarize_grayscale_contrast_nodes`、
      `test_image_sequence_input_allows_single_image`、`test_gif_export_preview_1to1`、
      `test_color_depth_enablement_disabled`、`test_color_depth_bw_keeps_alpha_and_all_dithers`
      （黑白 × 四种仿色：RGB ⊆ 纯黑白 + 半透明/全透明 alpha 保留）、
      `test_color_depth_grayscale_and_bw` 断言升级（黑白输出 RGB ⊆ 纯黑白）。
41. **运行键 qtawesome 化 + 运行键可中断 + 状态栏保持原消息**（用户需求，2026-08）：
    - **运行键图标改为 qtawesome**：`ParameterPanel.run_button` 不再用
      `QToolButton(arrowType=RightArrow)`（Qt 内置箭头近似），改为 `qta.icon`——
      空闲 `msc.run`（播放，`#62b4ff`）、运行中 `msc.stop-circle`（红色停止）。
      图标随节点状态切换：`set_status(\"running\")` 时变为停止图标（tooltip
      「停止运行」），其余状态恢复播放图标（tooltip「运行节点」）；`setIconSize(16,16)`
      保持节点紧凑。
    - **节点「运行」键兼作「停止」**（原仅顶栏工具栏有中断功能）：`run_requested`
      改连 `_on_node_run_clicked`——`worker.busy` 时调用与顶栏共用的
      `_stop_running()`（置取消标志、关自动模式、状态栏提示），空闲时走
      `run_to(node, clear_preview=True)`；`_on_stop_clicked` 收敛为 `_stop_running()`
      的薄封装。运行中点击任意节点运行键即中断当前运行（协作式取消语义不变）。
    - **状态栏闪烁后保持原消息**（原行为：闪烁 3 次后显示「持续处理」5 秒）：
      `StatusBar._on_flash_tick` 闪烁结束改为 `showMessage(self._flash_message,
      self.HOLD_MS)`——原消息持续 5 秒后自动清除，不再显示「持续处理」；
      `PROCESSING_TEXT`/`PROCESSING_MS` 常量删除，`HOLD_MS` 取代 `PROCESSING_MS`。
      注意：这是对 §10 第 34 条「持续处理」语义的**用户主动反转**（§34 条目同步更新）。
42. **GIF 合成优化拆分 + 「序列处理」分类 + 设置管理器**（用户需求，2026-08）：
    - **GIF 合成节点「帧/透明优化」拆为两个 checkbox**：参数 `optimize`（帧/透明优化）
      拆分为 `optimize_layers`（帧优化）与 `optimize_transparency`（透明优化），
      默认均勾选。后端 `export_gif`/`_assemble_gif` 同步拆分：
      `optimize_layers` → `gif.optimize_layers()`（合并帧间未变化区域，
      `-layers Optimize`）；`optimize_transparency` → `gif.optimize_transparency()`
      （把帧间未变化的像素置为透明，`-layers OptimizeTransparency`）；
      执行顺序保持旧行为（先帧优化后透明优化），各自独立生效。
    - **序列往复/序列截取/抽帧独立为「序列处理」分类**：`NodeCategory` 新增
      `SEQUENCE = "序列处理"`（节点库分组位于「格式化」与「一般处理」之间），
      `PingPongNode`/`SequenceTrimNode`/`SamplingNode` 从 `PROCESS`（一般处理）
      迁入；其余一般处理节点（亮度/饱和度/色相/色彩平衡/二值化/灰度化/对比度/
      颜色深度）不变。kind 与执行语义不变，旧预设兼容。
    - **设置管理器（QSettings，软件根目录 settings.ini）**：新增
      `settings_manager.py`——`SettingsManager`（QSettings `Format.IniFormat`，
      文件 = `app_root_dir()/settings.ini`；测试可注入临时路径）：
      * **颜色主题**（`ui/theme`，浅色 `light`/深色 `dark`/跟随系统 `system`）：
        `apply_color_scheme` 映射到 `app.styleHints().setColorScheme(
        QtGui.Qt.ColorScheme.Light/Dark/Unknown)`；`apply_theme` 启动时按设置
        应用（默认深色，保持原行为）；
      * **连线样式/背景网格**（`view/pipe_style`/`view/grid_mode`）：**设置界面
        不可见**，由工具栏「连线样式」「背景网格」按钮切换后自动保存
        （`toggle_pipe_style`/`toggle_grid_mode` 末尾写入设置），MainWindow 启动
        时按设置恢复画布（默认曲线连线 + 网格线背景）；
      * **设置对话框** `SettingsDialog`：固定尺寸（440×340）、模态，QTabWidget
        切换「设置」/「关于」页；「设置」页含颜色主题下拉
        [浅色, 深色, 跟随系统]（变更即时应用并保存）、**透明背景色下拉
        [绿幕色, 品红色]**（`view/alpha_bg`，默认绿幕，变更即时保存并发出
        `alpha_bg_changed` 信号由主窗口应用到 1:1 查看节点面板，§10 第 50 条）
        与「重置设置」按钮；
        「关于」页显示程序名/版本/简介/技术栈/设置文件路径；
      * **重置设置**：恢复默认 = **深色主题 + 网格线背景（lines）+ 曲线连线
        （curved）+ 绿幕透明背景**，同步下拉框、即时应用主题，并发出 `reset_requested` 信号
        由主窗口 `_apply_view_settings` 重应用连线/网格。
      顶栏新增「设置」按钮（`settings_action`）→ `open_settings()`。
    - 测试：新增 `tests/test_settings.py`（14 项：默认值/文件落盘/读写往返/非法值
      回退/重置、`apply_theme` 读设置、MainWindow 启动恢复与工具栏切换自动保存、
      对话框固定尺寸/两页/下拉/重置信号）；`test_gif_export_params_slimmed` 断言
      两个独立 checkbox、`test_sequence_trim_node_registered_and_panel` 断言
      「序列处理」分类、新增 `test_sequence_processing_category_is_separate`。
43. **序列逐帧 PNG 导出并行化**（用户需求，2026-08：颜色深度节点「导出比处理还慢」）：
    - **背景与实测**：颜色深度节点（wand 路径）逐帧导出用 `WandImage(image=frame)`
      克隆 + `save()`，ImageMagick 默认 PNG quality=75（自适应滤波 + zlib5）；
      基准（30 帧 1920×1080 RGBA）导出 ≈**6.2s**，比处理本身还久。结论：
      **克隆几乎免费**（MagickCloneImage 30 帧 ≈ 2ms），瓶颈是 ImageMagick PNG
      编码器（同数据比 Pillow 慢 3–4 倍），且导出链路只用单核。
    - **方案：导出并行化**——PNG 编码期间 GIL 释放（Pillow zlib 段 / wand 经
      ctypes 调 C 库），线程池可真实利用多核。模块常量
      `PNG_EXPORT_WORKERS = min(8, max(2, os.cpu_count() or 4))`。
    - 改动：
      * `color_reduce_sequence`（颜色深度）：克隆出独立帧后交给
        `ThreadPoolExecutor` 并行 `save()`（每线程只碰自己的克隆，wand 线程安全）；
        实测 1080p 30 帧 **6.2s → 1.6s（≈4x）**；
      * `adjust_color`/`binarize_sequence`/`grayscale_sequence`/`contrast_sequence`
        （PIL 系）：新增共享辅助 `_parallel_pil_export`——worker 线程内打开+处理+
        保存到临时名（`.tmp_<i>.png`），主线程按源顺序 `os.replace` 整理命名
        （`frame_<顺序号>.png`，与旧命名一致；支持返回 None 跳过帧）；实测
        1080p 30 帧 **1.4s → 0.4s（≈3.3x）**；
      * `_format_video`/`_format_animated_image`（流式解码）：解码循环保持单帧
        流式，保存经有界信号量 `BoundedSemaphore(PNG_EXPORT_WORKERS×2)` 提交
        线程池——内存上界 ≈ 2×workers 帧（1080p ≈ 8 帧 ≈ 66MB），**不整段缓冲**
        （原「内存峰值≈单帧」约定更新为「解码单帧 + 保存缓冲 ≤ 2×workers 帧」）；
      * `_format_static_sequence`：同样走 `_parallel_pil_export`（截取窗口跳帧
        语义保留，尺寸取首帧）。
    - 输出不变：PNG 编码确定性，串行/并行产物 **IDAT 像素逐字节一致**
      （仅 PNG `tIME` 时间戳块因保存时刻不同而不同，属正常元数据）。
    - 可选进一步优化（**未启用**，保持输出体积/语义不变）：wand
      `compression_quality=45`（+4% 体积，约 -20% 时间）。
      （PIL `compress_level=1` 已按用户决策启用为默认，见 §10 第 44 条；
      「GIF 解包双重编码」已通过原始 RGBA 字节直取消除，见 §10 第 45 条。）
44. **缓存 PNG 不压缩（速度优先，用户决策）**（2026-08）：
    - 中间帧/缓存 PNG 不追求体积：新增常量 `PNG_CACHE_COMPRESS_LEVEL = 1`。
    - **实测结论**（30 帧 1920×1080 RGBA，8 线程并行）：**零压缩 level=0 反而
      比 level=1 慢**（241ms/237MB vs 198ms/9.3MB）——零压缩写入约 8MB/帧，
      I/O 成为瓶颈；level=1（zlib 最小压缩）是实测速度最优值，体积仅比
      level=6 大 ~45%，且读写都省 CPU。故取 1 而非字面零压缩；
      如需零压缩把常量改为 0 即可。
    - PIL 路径（格式化/色彩/二值化/灰度/对比度）：`_parallel_pil_export` 默认
      `compress_level=PNG_CACHE_COMPRESS_LEVEL`，`_parallel_pil_save_bounded`
      同步使用。
    - wand 路径（颜色深度导出、GIF 解包内存 blob）：`_save_wand_png` 与
      `_format_animated_image` 显式设置 `png:compression-level=1` +
      `png:compression-filter=0`（关闭默认 quality=75 的逐扫描线自适应滤波，
      它是 IM PNG 编码耗时大头）。颜色深度产物均为索引色/灰度图
      （640×360 实测 1–8KB/帧），压缩本身影响小——并行导出（§10 第 43 条）
      才是主加速。
    - 像素不变：压缩级别不影响像素，level 1/6 产物**解码后逐像素一致**。
    - 注意：缓存体积上升（RGBA 1080p 约 9.3MB/30 帧 vs level=6 的 6.4MB），
      清缓存/重跑机制不变；「格式化 PNG 输出」节点复制缓存帧导出，
      导出文件同样为 level=1。
45. **GIF 解包去掉双重编码（原始 RGBA 字节直取）**（用户需求，2026-08）：
    - 旧路径每帧：wand 克隆 → `make_blob('png')`（wand PNG 编码）→ PIL 解码
      → 裁剪/缩放 → PIL 再编码——一次解码两次编码，且 wand 编码在**串行**主循环。
    - 新路径：新增 `_wand_rgba_bytes`（`MagickExportImagePixels` 经 ctypes
      直取 CharPixel 原始 RGBA 字节，C 级 memcpy，绕过 PNG 编解码）；
      主循环 = 原始字节 → `Image.frombytes` → PIL 裁剪/缩放（与其它格式化
      路径**同语义，像素不变**）→ 有界线程池并行 PNG 编码保存。
    - 实测（24 帧 480×270，主循环串行段）：**40.2ms/帧 → 1.6ms/帧（≈26x）**；
      两种路径像素完全一致（PNG 无损，读到的都是 coalesce 帧的真实 RGBA；
      仍不强制 alpha_channel，alpha 掩码来自 coalesce）。直读序列帧
      （`frame.wand`，`sequence[index]` 已把迭代器指到对应帧）与克隆后读取
      结果一致，克隆一并省略。
    - 端到端（真实 GIF，含并行 PNG 编码 + 写盘）：big.gif 956×488×1185 帧
      **14.8ms/帧**（产物 470MB）；toki-2.gif 194×194×117 帧 1.8ms/帧；
      yy记录.gif 240×240×13 帧 3.9ms/帧。
    - 注意：`_wand_rgba_bytes` 按 8-bit/通道读取（GIF 本身即 8-bit），
      CharPixel 存储；若未来接入 16-bit 源需改存储类型。
46. **序列相加 + 序列倒带 + RGBA 通道分离 + 1:1 查看滑条化**（用户需求，2026-08）：
    - **序列相加节点**（`sequence_add`，序列A/序列B → 序列，序列处理分类）：以 A 序列
      分辨率为基准，把 B 序列按所选缩放算法与缩放策略缩放后追加到 A 末尾（A 帧原样
      复制，像素不变；B 帧逐帧处理）。
      - 缩放算法（`resample` 下拉）：最近邻/双线性/双三次/兰索斯（PIL `Image.resize`
        重采样，默认兰索斯）；
      - 缩放策略（`strategy` 下拉，默认「适合」）：**拉伸**=不保纵横比铺满画布；
        **填充**=保纵横比放大到铺满（cover，溢出居中裁剪，保证画面填满）；
        **适合**=保纵横比缩小到完整容纳（contain，居中贴在透明画布上，未填满区域为
        全透明黑 rgba(0,0,0,0)，保证画面无裁剪）。产物 `has_alpha` 恒 True。
      数值防呆：未知策略/算法、空序列、缺输入均抛清晰中文错误（`backend.concat_sequences`）。
    - **序列往复 → 序列倒带**（`PingPongNode`，kind 稳定 `ping_pong`，NODE_NAME 改为
      「序列倒带」）：不再自行追加序列（`backend.ping_pong` → `rewind_sequence`，只倒序
      输出）。如需往复（原序列+倒带），由用户再接「序列相加」节点实现——倒带与相加
      组合取代原往复的单一职责。
    - **RGBA 通道分离节点**（`channel_split`，序列 → 红/绿/蓝/透明度四个序列，一般处理）：
      `backend.split_channels` 逐帧把 RGBA 四通道拆开，**每个通道输出为灰度图**
      （通道值复制到三通道 R==G==B、alpha 恒 255 不透明）——透明度通道的灰度值即原
      alpha 值（255=不透明，0=全透明），便于直接预览与下游处理（透明像素若保留原
      alpha 会在预览中不可见）。
      **多输出端口机制（架构新增）**：执行计划 `ui._execution_plan` 的上游条目携带
      **输出端口名**（`(source, value, port_name)`），`_execute_step` 对 `MultiOutput`
      （domain.py 新增容器，`ports = {端口名: 值}`）按端口名取出对应通道喂给下游；
      `preview_path_for_node` 取首个可显示通道（红通道）、`describe_output` 按端口名
      逐通道给出帧数/尺寸摘要、`_feed_sequence_frames` 喂首个通道帧到滑条。
      单输出节点不受影响（端口名无实际作用，值即整个产物）；旧预设中 `channel_split`
      不存在（新增节点），其余节点端口/参数结构未变。
    - **图片1:1分辨率查看节点**（`res1to1_view`）：面板改为 `scrub_frames=True` +
      `preview_1to1=True`，可**滑条逐帧查看序列**，不再仅限于单张图片：
      - 序列输入 → 返回全部帧（`AnalysisResult.frames`），滑条逐帧 1:1 查看；
      - 静态图片序列清单（未被裁剪/截取/缩放修改，即原始帧）→ 滑条逐张查看源文件；
        已被修改的清单回退为首帧预览（避免滑条内容与预览不一致）；
      - GIF 清单 → 仍直接返回源 GIF（QMovie 播放动画）；视频清单 → 仅首帧（无滑条）。
      `ParameterPanel.set_sequence_frames` 对 `AnalysisResult.frames` 同样生效
      （`ui._feed_sequence_frames`）。
47. **多输出端口执行计划**（架构新增，§10 第 46 条的一部分）：执行计划上游条目由
    `(source, value)` 扩展为 `(source, value, output_port_name)`；`_execute_step` 按
    端口名从 `MultiOutput` 容器取值。NodeGraphQt 的 `output_data` 仍是单值——多输出
    节点的 `output_data` 整体存 `MultiOutput`，下游在解析时才按端口名取通道。
48. **GIF 预览透明修复（Qt QMovie 忽略透明色索引）**（用户需求，2026-08）：
    - **现象**：gif 合成节点导出的带透明 GIF（如 `gif_sample/transparent.gif`：
      第 1 帧全不透明、第 2–4 帧左右区域透明）在预览框播放时，透明区域显示为
      **黑色/白色**（第 2 帧黑、第 3–4 帧白），而序列预览（导出前与重新导入解码后）
      均正常。
    - **根因**：Qt 6.11.1 的 QMovie/GIF 解码器**不应用透明色索引**——把透明像素按
      调色板对应颜色**不透明**渲染（实测 `currentPixmap()` 中 alpha=255、RGB=索引 0
      的调色板色）。该 GIF 各帧带**局部颜色表**，索引 0 在全局表为 (4,6,7) 深色、
      在后续帧局部表为白色 → 第 2 帧黑、第 3–4 帧白。文件本身有效（Wand coalesce
      解码 alpha=0，序列预览正常），问题纯在 Qt 渲染层。
    - **修复**：`ParameterPanel` 新增 `GifPreviewPlayer`（Wand 解码的自定义 GIF
      播放器，`node_base.py`）——与格式化解包同源（coalesce + `_wand_rgba_bytes`
      直取 RGBA），QTimer 按帧延迟驱动换帧，**透明区域 alpha=0 正确显示**（与序列
      预览一致）；`show_preview` 对声明了透明索引（`media_info.gif_playback_info`
      结构解析）且估算 RGBA 内存 ≤ 64MB、帧数 ≤ 512 的 GIF 走自定义播放器，
      其余（大 GIF 如 big.gif 1185 帧 ≈2.2GB、无透明 GIF）仍走 QMovie 流式播放，
      避免预览卡顿与内存暴涨；Wand 不可用时回退 QMovie。`release_preview` 统一
      停止播放器并关闭 Wand 句柄。
    - 测试：`test_transparent_gif_preview_uses_custom_player`（导出→重导入预览往返，
      第 1–3 帧透明区域 alpha=0、中心不透明、释放恢复 200×200）、
      `test_transparent_gif_preview_scaled_preserves_alpha`（默认 200×200 框缩放
      预览仍保留透明像素）、`test_big_gif_preview_keeps_qmovie`（大 GIF 不进入
      自定义播放器）。
49. **画面裁剪可视化（红线拖拽）**（用户需求，2026-08）：裁剪节点滑条改四条红色
    可拖拽裁剪线。新增 `CropOverlayWidget`（`node_base.py`）替换裁剪节点预览区
    （`ParameterPanel(crop_overlay=True)`，`CropNode.create_panel()` 覆写）——
    源图 + 红框（框外压暗）+ 四角手柄 + 三分辅助线，拖边/拖角/框内平移，越界
    自动钳制；面板新增「结果」96px 缩略图实时预览裁剪结果（QPixmap.copy，不依赖
    运行）；`ui.preview_path_for_node` 对 crop 优先返回上游清单预览
    （`_crop_overlay_source`，未应用本节点裁剪）。执行链路零改动（`execute` 仍读
    四个百分比参数），序列化/预设兼容（参数仍是 left/top/right/bottom 属性）。
    另：滑条与裁剪拖拽新增**手势撤销折叠**——`MainWindow._param_gesture_*` 用
    `graph.begin_undo/end_undo` 把整个手势合并为一条撤销记录，宏在首次真实变化时
    才开启（空手势零记录）；`_params_changed` 只写值变化的键。
    测试：`tests/test_crop_overlay.py` 19 项（坐标映射纯函数/拖拽与钳制/面板集成/
    MainWindow 撤销折叠与预览路径/paintEvent 渲染像素回归）。坑：①角命中命名
    「tl/tr/bl/br」必须与 `_apply_gesture` 分支一致（曾因返回「lt」导致角拖拽失效）；
    ②QTest 鼠标事件在 pytest-qt teardown 触发 Windows access violation → 改用
    `QApplication.sendEvent` 同步投递 `QMouseEvent`；③PySide6 `QPainter.drawPixmap`
    无两参 `(QRectF, QPixmap)` 重载（用户实测运行节点时 paintEvent 抛 TypeError）→
    用三参 `drawPixmap(fitted, pixmap, QRectF(pixmap.rect()))`，并加
    `test_overlay_paint_event_renders_image_and_red_lines`（`widget.grab()` 触发
    真实 paintEvent，断言图像区/红框边像素）防回归。
50. **RGBA 通道合并 + 1:1 查看透明背景 + 自动模式报错不弹窗**（用户需求，2026-08）：
    - **RGBA 通道合并节点**（`channel_merge`，一般处理，序列→序列）：
      `ChannelMergeNode` 四输入（红通道/绿通道/蓝通道/透明度通道，全部 SEQUENCE）
      一输出（序列图片），与 `channel_split` **互逆**——`backend.merge_channels`
      逐帧取各输入的灰度值（`convert("L")`）作为对应通道值合成 RGBA，
      split→merge 往返像素级还原（含半透明像素）；帧滑条预览。
      - **透明度通道可空**：未连接（None）时按**不透明**处理（alpha=255），
        由执行计划**未连接端口占位**保证位置正确（见下）；
      - **数值防呆**：红/绿/蓝任一未连接或为空序列、各通道序列**长度不一致**
        （用户需求核心校验）、各通道帧**尺寸不一致**均抛清晰中文错误。
    - **执行计划未连接端口占位**（架构增强，配合合并节点的可空输入）：
      `ui._execution_plan` 遍历输入端口时对**未连接端口生成占位条目**
      `("none", None, "")`（此前只收集已连接端口，多输入节点无法区分
      「未连接」与「连接了空值」，位置也会因跳过的端口错位）；
      `_execute_step` 把占位解析为 `None` 输入。单输入节点行为不变
      （无连接 → inputs=[None] → 仍报「节点无输入」）；序列相加的
      「需要连接两个输入序列」校验语义不变（未连接端口为 None）。
    - **图片1:1分辨率查看「透明背景」勾选框**（用户需求，2026-08）：
      `ResolutionViewNode` 新增 `transparent_bg`（bool，默认 False）参数；
      `ParameterPanel(..., preview_bg_param="transparent_bg")`——该勾选框为
      **纯显示选项**：`make_parameter_widget` 的 bool 分支对 `preview_bg_param`
      命中的参数只连接 `_refresh_preview_bg`（刷新预览框背景色），**不触发
      changed/运行**；`set_values` 末尾统一刷新（预设/克隆恢复背景）。
      - 背景色由**设置管理器**定义：新增 `view/alpha_bg`（`green` 绿幕 /
        `magenta` 品红，默认绿幕 `#00b140`），`SettingsDialog` 设置页新增
        「透明背景色」下拉（即时保存 + `alpha_bg_changed` 信号）；
        `MainWindow._bind_node` 按设置注入 `panel.set_preview_bg_color(...)`，
        `_apply_alpha_bg_color` 在设置变更/重置后应用到全部节点面板。
      - 效果：勾选后预览框透明像素直接透出绿幕/品红背景，便于检查序列
        透明通道（静态图、GIF 播放、滑条逐帧均生效）。
    - **自动模式报错不再弹窗/不关闭自动模式**（用户需求，2026-08）：
      `_run_failed` 与 `run_to` 的计划校验 except 分支在 `self.auto_mode`
      开启时不再 `QMessageBox.critical`、不再 `auto_action.setChecked(False)`——
      错误由**底部状态栏**显示（「运行失败：…」），节点面板标记 error；
      **手动运行**（自动模式关闭）仍弹窗。自动模式保持开启后，用户修正
      参数/连线可继续自动重算（`test_auto_mode_error_then_recovers`）。
    - 测试：`tests/test_channel_merge_and_transparent_bg.py` 19 项
      （节点注册/往返还原/透明度空=不透明/位置占位/长度不等/缺必填/空序列/
      尺寸不一致 raise/全链路透明度可空；1:1 透明背景参数与勾选刷新/
      纯显示不触发运行/设置默认与往返/对话框下拉/MainWindow 注入与变更；
      自动模式报错不弹窗且保持开启/手动仍弹窗/报错后修正可恢复）。
51. **唯一定义源头重构（options.py + 构造期一致性校验）**（2026-08，用户需求）：
    - **背景**：choice 参数的三元组「显示标签 / 机器键 / 实际传参值」历史上散落在
      backend 的 `*_CHOICES` / `*_KEYS` / `*_MAP` 三套平行全局与节点内的默认值中，
      改一处漏一处——「兰索斯→Lanczos」改名后 `RESAMPLE_KEYS` 只改了 backend、
      测试仍传「兰索斯」导致运行时 KeyError；「1:1 查看透明背景色」同时定义在
      settings_manager（`#00FF00`）、ui.py 的映射表（`#00ff00`）与 node_base 的
      面板默认（`#00b140`）三处且三值不一。同类问题还有：导出节点 kind 字符串集合
      （`GIF_SINK_KINDS` / `PNG_SINK_KIND`）与固定缓存文件名（`preview.gif` /
      `preview_frames`）在 ui.py / nodes.py 平行维护；裁剪 overlay 接管的参数名
      （`CROP_OVERLAY_PARAMS`）与 CropNode 声明平行。
    - **新增 `options.py`**：`ChoiceOption(label, key, value)` + `ChoiceGroup`，
      把「标签 / 机器键 / 传参值」绑定为一个对象；派生 `labels`（下拉显示与预设
      持久化值）、`key_of(label)`（传后端）、`value_for_key(key)`（后端查值，
      如 PIL `Resampling`）、`labels_of_keys(*keys)`（互斥规则允许取值）。
      `RESAMPLE`（含 PIL Resampling 传参值）、`SCALE_STRATEGY`、`COLOR_REDUCE_ALGORITHM`、
      `DITHER` 四个选项组定义于此；backend 不再维护平行常量，按机器键分支/校验。
    - **`ParamDefinition` 新增 `options` 字段**：提供后 kind 恒为 "choice"、
      choices/default 由选项组派生，节点声明变为
      `P("resample", "缩放算法", kind="choice", options=RESAMPLE)`；
      `enabled_when` 的允许取值由 `labels_of_keys` 派生，不再手写标签串。
    - **构造期一致性校验（漂移即报错）**：`ParamDefinition.__post_init__` 校验
      choice 默认值 ∈ choices；`NodeDefinition.__post_init__` 校验 enabled_when
      的被依赖参数存在、允许取值 ⊆ 被依赖参数选项。任何「改了一处漏了另一处」
      在节点声明/目录构建时立刻抛清晰中文错误，而不是运行期 KeyError。
    - **透明背景色单一源头**：存储值即 CSS 色值（`ALPHA_BG_GREEN` / `ALPHA_BG_MAGENTA`），
      ui.py 删除第二份「存储值→色值」映射（直接 `settings.alpha_bg()` 透传）；
      `ParameterPanel._preview_bg_color` 默认改为 `ALPHA_BG_GREEN`（此前 `#00b140`
      与设置默认 `#00FF00` 不一致）。
    - **导出终端节点契约**：`GifExportNode.EXPORT_KIND="gif"` /
      `PngExportNode.EXPORT_KIND="png"` 与 `CACHE_FILENAME`（`preview.gif` /
      `preview_frames`）声明在节点类上；ui.py 的导出分派、固定缓存保留按类属性
      派生，删除 `GIF_SINK_KINDS` / `PNG_SINK_KIND` / 缓存路径字符串常量。
    - **裁剪 overlay 参数名派生**：`ParameterPanel` 在 `crop_overlay=True` 时
      从节点定义的 params 派生接管参数名，删除平行常量 `CROP_OVERLAY_PARAMS`。
    - **设置项单一源头（SettingGroup）**：settings_manager 的「主题/透明背景色」
      同样由多套平行全局组成（值常量、CHOICES 元组、getter/setter 校验元组、
      apply 映射字典四处），新增选项需改 5+ 处。新增 `SettingOption(label, value,
      payload)` + `SettingGroup`：`THEME`（载荷 = Qt ColorScheme 枚举）与
      `ALPHA_BG`（存储值即 CSS 色值）两组为唯一源头，`choices`（下拉）、
      `value_set`（校验）、`default`、`payload_of`（apply 映射）全部派生；
      旧常量（`THEME_LIGHT` 等）保留为**由组派生的兼容别名**（改名即导入期
      KeyError 暴露漂移）；`apply_color_scheme` 不再维护平行字典；
      `ParameterPanel` 默认背景色改用 `ALPHA_BG.default`。
    - 测试：既有断言全部改为引用选项组（`RESAMPLE.labels` / `RESAMPLE.default` 等）；
      原 4 个失败（兰索斯 KeyError ×3、`#00b140` 注入断言 ×1）随重构修复；
      新增 `test_setting_groups_are_single_source`（choices/默认值/载荷/别名一致 +
      漂移构造报错）；全量 159 项通过。
---

## 11. 已知限制与改进方向

1. **~~跨模式截取混链不可合成~~（已修复，见 §6.2/§10 第 28 条）**：截取节点改为
   串行合成（`compose_trim`），后级基于前级窗口进一步截取，跨模式（time↔frame）
   同样叠加。跨模式合成所需的帧率用「总帧数 / 总时长」估算，对 VFR（可变帧率）
   视频为近似值；帧窗口换算的边界取整亦为近似（精确到帧号取整）。
2. **重命名不重排布局**：NodeGraphQt 对 `name` 属性不触发 `draw_node`，节点尺寸创建时定型。
   如需即时适配，可在重命名路径主动调用 `node.view.draw_node()`（未实现）。
3. **目录构建需 QApplication**：`_definitions_by_class()` 实例化全部节点类（约 57 ms），
   只能在 QApplication 存在时调用；无 GUI 的脚本场景需先建 Qt 应用。
4. **旧预设不兼容**：`TrimNode`/`kind="trim"` 已移除；且截取节点参数已从秒/帧号 → 百分比（0–100%）
   又改为「起点 % + 持续秒数/帧数」（`start`/`duration`），旧预设中的 `start`/`end` 数值
   会被重新解释或丢失，需重建（无迁移实现；如需兼容，可注册 `TrimNode` 别名类并映射到 `time_trim`）。
5. **`engine.py` 未使用**：`ExecutionGraph`/`RuntimeNode` 无任何引用（历史遗留）。
   建议：删除，或作为框架无关引擎恢复用于无 GUI 测试/批处理。
6. **视频首帧提取成本**：`extract_first_frame` 用 PyAV 解码至首个关键帧（首个 GOP），
   成本随 GOP 长度增长；对预览而言可接受，极端长 GOP 视频可考虑 seek 到首个关键帧。
7. **GIF 后端**：仅使用 Wand（不再需要 `magick.exe` CLI）。若部署环境连 ImageMagick 动态库都没有，GIF 解包/导出会报错（视频链路不受影响）；发行时需随程序携带 ImageMagick 运行时（§13）。
8. **进度粒度**：移除 `MagickSetImageProgressMonitor` 后（§10 第 12 条），GIF 的
   coalesce/量化/优化等长操作期间进度条为不确定态（逐帧/逐阶段仍有显式进度）。
9. **测试现状**：`tests/test_nodes_refactor.py` 55 项 + `tests/test_stop_and_preview.py` 6 项
   + `tests/test_logging_and_cache.py` 3 项 + `tests/test_backdrop.py` 8 项
   + `tests/test_status_bar.py` 4 项 + `tests/test_png_export.py` 5 项
   + `tests/test_settings.py` 14 项 + `tests/test_crop_overlay.py` 19 项
   + `tests/test_channel_merge_and_transparent_bg.py` 19 项（共 **158 项**：原有 139 + 新增 19 项通道合并/透明背景/自动模式报错）
   （offscreen，`QT_QPA_PLATFORM=offscreen`），
   覆盖目录/构造/预设往返/标题宽度/widget 居中/首帧预览/裁剪合成/截取合成（同模式与**跨模式串行叠加**）/抽帧（整数与小数比值）/序列产物无帧率字段/
   GIF 解包 alpha/GIF 快速探测/截取起始帧预览/重跑清缓存/GIF 合成导出全链路/日志与缓存目录/背景框（节点库按钮、覆盖选中节点、无选中居中、双击改名、撤销删除、删除不影响框内节点、预设往返）/
   颜色深度节点（PS 式参数结构、可感知+图案、受限(Web)→216 web-safe、阈值图×级别、Lab 随样性、
   灰度与黑白（黑白=纯黑白 + alpha 保留 + 四种仿色）、互斥控件置灰、杂色仿色、
   Windows/Mac OS 系统色板、色板 PNG 自愈与可替换）/
   序列截取（int 起止帧、[start, end) 半开区间、四类防呆报错）/二值化/灰度化/对比度/单张非序列图片输入/
   GIF 合成预览框 1:1/GIF 合成优化拆分（帧优化/透明优化两个独立开关）/
   「序列处理」分类独立（序列往复/序列截取/抽帧）/
   序列逐帧 PNG 导出并行化（颜色深度 wand 并行 / 色彩、二值化、灰度、对比度
   与格式化 PIL 并行；串行/并行产物像素一致）/
   GIF 解包原始 RGBA 字节直取（去掉 wand PNG→PIL 双重编码，主循环提速 ~26x，
   像素与 PNG blob 路径一致）/
   设置管理器（QSettings 默认值与文件落盘、读写往返、非法值回退、重置；apply_theme 读设置；
   MainWindow 启动恢复连线/网格、工具栏切换自动保存；设置对话框固定尺寸/两页/主题下拉/重置信号）/
   RGBA 通道合并（注册/分离往返像素还原/透明度空=不透明/位置占位/长度不等/缺必填/空序列/尺寸不一致/
   全链路透明度可空）/
   1:1 查看透明背景（勾选刷新绿幕/品红、纯显示不触发运行、设置默认与往返、对话框下拉、MainWindow 注入）/
   自动模式报错不弹窗且保持开启、手动仍弹窗、报错后修正可恢复；
   视频链路在开发期用 PyAV 现场生成 mp4 验证过（未固化为测试文件）；GIF 链路依赖本机 ImageMagick。
   注意：Hermes 环境的 `PYTHONPATH` 会把 hermes-agent venv 注入 sys.path（PIL 等被遮蔽），
   测试若出现 wand 原生崩溃/异常，先确认 `sys.path` 中无 `hermes-agent` 条目。
   另：QTest 注入鼠标事件在 pytest-qt teardown 的 processEvents 阶段触发 Windows 原生
   access violation（offscreen），控件交互测试改用 `QApplication.sendEvent` 同步投递
   `QMouseEvent`（`tests/test_crop_overlay.py` 的 `send_mouse` 辅助）。
10. **可视化裁剪 overlay 为静态首帧**：`CropOverlayWidget` 显示的是输入清单的静态预览图
    （视频/GIF 的首帧），红框作用于全部帧；对 GIF 动画预览可考虑在 overlay 上叠加
    `GifPreviewPlayer` 播放（未实现）。overlay 交互区固定 200×200，图像等比适配
    （可放大也可缩小，与其它预览「只缩小」约定不同，属裁剪交互的有意取舍，见
    `CropOverlayWidget` 类注释）。

---

## 12. 验证方式

```bash
cd "<workspace>/anime-gif-node-studio"
./.venv/Scripts/python.exe -m pytest -q        # 104 项：全部通过
PYTHONPATH=src QT_QPA_PLATFORM=offscreen ./.venv/Scripts/python.exe -m pytest -q
```

- pyproject 已配置 `pythonpath=["src"]`、`testpaths=["tests"]`。
- `test_title_does_not_inflate_node_width` 曾因环境问题在全量套件内失败（已修复）：
  offscreen 字体库**无中文字体**，qtawesome 首次 `icon()` 注册应用字体后中文度量
  坍缩为 0（`QFontMetrics.horizontalAdvance('视频输入')` 48 → 0），「重命名后标题
  撑大节点宽度」断言随之失效；该现象只存在于 offscreen（真实 Windows 有中文字体，
  不受影响）。修复：长标题改用 ASCII（`"V"*40`），宽度公式本身与字形无关。
- 新增 `tests/test_logging_and_cache.py`：loguru 日志写入软件根目录 `logs/app.log`
  且内容可见；开发模式 `app_root_dir()` = 项目根；`MainWindow` 默认工作区 =
  `app_root_dir()/cache`（monkeypatch 临时目录，不污染项目根）。该文件按文件名
  排序先于其它 MainWindow 测试运行，先把日志 sink 绑到临时目录。
- 跨模式截取回归：`test_cross_mode_trims_compose_on_video`（时间截取 → 帧位截取，
  帧窗 [11,13)、格式化产物恰 2 帧）、`test_cross_mode_trims_reverse_order_composes`
  （反向顺序同样串行合成）、`test_trim_chain_uses_relative_percent`（百分比相对
  前级窗口而非整段源）。
- 「抽帧」节点回归：`test_sampling_node_decimates_exact_ratio`（30→10 间隔 3 恰取
  每 3 帧）、`test_sampling_node_fractional_ratio`（30→12 间隔 2.5 目标帧驱动取
  源 0,2,5,8,…）、`test_sampling_node_keeps_all_when_output_ge_input`（输出 ≥ 定义
  不抽帧）、`test_sampling_node_rejects_nonpositive_fps`；序列产物无帧率字段：
  `test_sequence_artifact_has_no_fps_field`（`SequenceArtifact` 无 `fps` 字段 +
  元数据不含「帧率」）。
- 「颜色深度」节点回归（`DitherNode`，PS 式）：`test_dither_node_registered_and_panel`
  （algorithm/colors/dither/map/levels 参数结构与默认值）、
  `test_dither_sequence_reduces_colors`（可感知 + 图案 o8x8,6 → ≤216 色 + alpha 保留）、
  `test_dither_sequence_restrictive_web`（受限(Web) → 全部落在 216 web-safe 色板）、
  `test_dither_sequence_all_maps_and_levels`（官方 19 + 自定义 diag5x5/hlines* × 级别）、
  `test_color_depth_perceptual_reduces_colors`（随样性 = Lab 空间量化 ≤16 色）、
  `test_color_depth_grayscale_and_bw`（灰度 R==G==B 且 ≤8 色；黑白扩散 ≤2 色）、
  `test_color_depth_noise_dither`（杂色 = 均匀加噪后无仿色量化 ≤32 色）、
  `test_color_depth_system_palettes_windows_macos`（Windows/Mac OS 输出 ⊆ 系统色板集合）、
  `test_system_palette_png_files`（data/palettes/*.png 存在可解析、缺失自愈生成、
  已有文件优先即用户可替换）。
- 新增 `tests/test_stop_and_preview.py`：1:1 预览框完全按素材原始尺寸显示
  （big.gif 956×488、toki-2.gif 194×194、静态 800×400 PNG 均不缩放）、释放后恢复
  200×200、`ExecutionWorker.cancel()` 中断运行、顶栏「停止」按钮与代码构建的
  Graph/Nodes/Pipes 菜单。
- 新增 `tests/test_toolbar_clone_help_auto.py`：顶栏视图/克隆按钮存在且循环切换
  不崩溃；克隆节点参数一致/面板已绑定/状态为脏；悬停节点库按钮显示说明、离开回退
  到选中节点/默认文案、创建节点后无需点击即显示说明；spinbox 关闭键盘逐键跟踪、
  键入期间不发 changed、提交（焦点离开）后恰好触发一次。
- 新增 `tests/test_toolbar_undo_redo_shortcuts.py`：撤销/重做按钮与常规快捷键
  （Ctrl+Z/Ctrl+Y/Ctrl+Shift+Z、保存 Ctrl+S）；单次撤销删除刚创建的节点、重做恢复、
  撤销后选中跟踪清理、空栈禁用；空格键切换自动模式、数值输入框获得焦点时放行。
- 新增 `tests/test_status_bar.py`：`MainWindow` 使用 `StatusBar` 子类；指定持续时间
  时按原语义显示并自动清除；未指定持续时间时先亮起 → 3Hz 闪烁 3 下 → 原消息持续
  显示（测试把 `FLASH_HZ`/`HOLD_MS` 压缩到几十毫秒；2026-08 起不再显示
  「持续处理」）→ 自动清除；新消息重置闪烁。
- 新增 `tests/test_png_export.py`：PNG 输出节点无路径参数、面板带「导出…」按钮；
  运行写固定缓存 `preview_frames/` 且重新运行清空旧帧；导出按钮弹保存框并把缓存帧
  复制为 `sequence_0001.png`…；未运行/有未运行修改时提示先运行；`export_node` 按
  kind 分发到 `export_gif`/`export_png`。
- 新增 `tests/test_nodes_refactor.py`：`test_sampling_node_has_scrubber`（抽帧滑条预览）、
  `test_frame_trim_chain_clamped_to_upstream_window`（截取串行合成窗口钳制 → 30 帧）、
  `test_sequence_trim_node_registered_and_panel` + `test_sequence_trim_slices_and_validates`
  （序列截取：int 起始/结束帧、[start, end) 半开区间、数值防呆四类报错）、
  `test_binarize_grayscale_contrast_nodes`（二值化阈值滑条/灰度化/对比度调整）、
  `test_image_sequence_input_allows_single_image`（单张非序列图片 → 单帧序列）、
  `test_gif_export_preview_1to1`（GIF 合成预览框与 1:1 查看节点一致）、
  `test_color_depth_enablement_disabled`（黑白/固定色板时颜色数置灰、非图案时阈值图/均匀色阶置灰）、
  `test_color_depth_bw_keeps_alpha_and_all_dithers`（黑白 × 四种仿色：RGB ⊆ 纯黑白 +
  半透明/全透明 alpha 保留）；`test_color_depth_grayscale_and_bw` 的黑白断言升级为
  「输出 RGB ⊆ {(0,0,0),(255,255,255)}」；
  `test_sequence_processing_category_is_separate`（序列往复/序列截取/抽帧独立为
  「序列处理」分类、其余节点不在该分类）、`test_gif_export_params_slimmed` 断言
  帧速/尺寸%/帧优化/透明优化两个独立 checkbox。
- 新增 `tests/test_settings.py`：`SettingsManager` 默认值（深色主题/曲线连线/网格线
  背景）与文件落盘、读写往返（模拟重启重新构造管理器）、非法值回退默认、重置；
  `apply_theme` 按设置应用主题（Fusion + 浅色/深色/跟随系统映射）；`MainWindow`
  启动时按设置恢复连线样式/背景网格（含无设置文件时的默认值）、工具栏「连线样式」
  「背景网格」切换后自动保存到设置、「设置」按钮存在、`_apply_view_settings` 重应用；
  `SettingsDialog` 固定尺寸（440×340）/模态、QTabWidget 含「设置」「关于」两页、
  主题下拉 [浅色, 深色, 跟随系统]（变更即时保存并应用）、「重置设置」恢复默认并
  发出 `reset_requested`。测试注入临时 settings.ini（`SettingsManager(tmp_path/...)`），
  不污染项目根。
- 手动冒烟：`uv run anime-gif-node-studio`（真实窗口）。
- 临时验证脚本模式：写一次性脚本 → 运行 → 删除（不进入工作区）。

---

## 13. 发行打包：需随程序携带的 ImageMagick 运行时

Wand 通过 ctypes 绑定 MagickWand/MagickCore 动态库，因此**发行包必须包含 ImageMagick 运行时文件**（`magick.exe` CLI 不需要）。以本机 `<programs-dir>\ImageMagick-7.1.1-Q16-HDRI`（约 59 MB）为例，拷贝以下内容到程序目录，并在启动时经 `configure_imagemagick()` 注入环境变量：

| 类别 | 文件 | 说明 |
|---|---|---|
| 核心 DLL | `CORE_RL_MagickCore_.dll`、`CORE_RL_MagickWand_.dll` | Wand 绑定目标（名称随版本/Q 深度变化，如 `MagickCore-7.Q16-HDRI-*.dll`） |
| 依赖 DLL | `CORE_RL_*.dll`（zlib/png/jpeg-turbo/lcms/xml/tiff/webp/freetype 等全部） | MagickCore 的编解码与图像库依赖 |
| 编解码模块 | `modules/coders/IM_MOD_RL_*.dll`（至少 PNG、GIF） | 按需格式的 coder；建议整目录拷贝（约 6 MB） |
| 滤镜模块 | `modules/filters/FILTER_*.dll` | resize/锐化等滤镜模块 |
| 配置 XML | `colors.xml`、`configure.xml`、`delegates.xml`、`english.xml`、`locale.xml`、`log.xml`、`policy.xml`、`thresholds.xml`、`type.xml`、`type-ghostscript.xml`、`sRGB.icc` | 颜色名/策略/类型定义；`MAGICK_CONFIGURE_PATH` 指向该目录 |
| VC 运行库 | `msvcp140*.dll`、`vcruntime140*.dll`、`vcomp140.dll`、`mfc140u.dll` | 目标机缺 VC++ 2015–2022 运行库时需携带 |

最小可用集合（只做 PNG/GIF 读写）≈ 核心 DLL + zlib/png 依赖 + `IM_MOD_RL_png_`/`IM_MOD_RL_gif_` + 配置 XML + VC 运行库；建议直接整目录拷贝（剔除 `magick.exe`、`uninstall*`、`ChangeLog*`、`index.html`、`images/` 等非运行文件）。

启动时 `configure_imagemagick()` 会设置：`MAGICK_HOME`、`WAND_MAGICK_LIBRARY_PATH`（Wand 的 ctypes 加载器）、`MAGICK_CONFIGURE_PATH`（配置 XML）、`MAGICK_MODULE_PATH`（modules/）、`PATH`（VC 运行库与依赖 DLL 解析）。

### 13.1 Nuitka standalone 打包（2026-08 修正：exe 启动报错排查）

构建命令（配置写在 `src/anime_gif_node_studio/__main__.py` 的 `# nuitka-project:` 指令里）：

```bash
uv run nuitka .\src\anime_gif_node_studio
```

即 `--mode=standalone --output-dir=dist --enable-plugin=pyside6,upx`，外加两个关键修正：

1. **`--include-module=PySide6.QtSvg`**：NodeGraphQt 经 `Qt.py`（qt_py shim）使用 QtSvg，
   Qt.py 用 `__import__("PySide6.QtSvg")` **动态导入**，Nuitka 静态分析看不到 → standalone 包缺
   `PySide6/QtSvg.pyd`（但 qt6svg.dll 与 qsvg 插件都在）→ 启动报
   `ImportError: cannot import name 'QtSvg' from 'Qt' (…dist\Qt.py)`（来自
   `NodeGraphQt/qgraphics/node_svg.py` 第 4 行 `from Qt import QtCore, QtGui, QtSvg, QtWidgets`）。
   注意：Nuitka standalone 的导入是**封闭世界**——编译期未注册的模块运行时不可导入，
   把 QtSvg.pyd 事后拷进 dist **无效**，必须在编译期注册。

2. **`_nuitka_av_shim.py`**（`__main__.py` 中 import）：PyAV 的 Python 模块是 Cython 编译的
   `.pyd`，它们在**运行时**才 `import av.utils` 等 cimport 伙伴模块（如 av/stream.pyd 解析
   cimport 符号），而这些模块没有任何静态导入者 → Nuitka 不注册 → 启动报
   `ModuleNotFoundError: No module named 'av.utils'`。shim 把 17 个运行时模块显式静态导入
   （集合由差分 `import av` 后 `sys.modules` 与包内静态导入语句算出，脚本见
   `<workspace>\nuitka-qt-repro\av_dynamic.py`）。**不能用 `--include-package=av` 替代**：
   它会重复包含已静态导入的 `av.codec.context`，在 Nuitka 4.1.3 触发
   `AssertionError: av.codec.context`（ModuleNodes.py avoid_duplicates，Nuitka 自身的 bug）。
   升级 PyAV 后若出现新的 `No module named 'av.xxx'`，重跑差分脚本扩充 shim 即可。

验证：`dist/anime_gif_node_studio.dist\anime_gif_node_studio.exe` 应能启动
（`QT_QPA_PLATFORM=offscreen` 下存活超过数秒即通过导入阶段；修复前 1 秒内退出并打印 traceback）。

---

## 附录：节点清单（25 个，`NODE_CLASSES` 顺序）

> 节点库除下列 25 个节点外，另有「背景」分组的**背景框**按钮（NodeGraphQt
> `BackdropNode`，`kind="backdrop"`）——它不是 StudioNode，不进 `NODE_CLASSES`，
> 无端口/参数/执行，仅作画布分组框；详见 §10 第 31 条。

| kind | 类 | 类别 | 输入→输出 | 说明 |
|---|---|---|---|---|
| `video_input` | `VideoInputNode` | 输入 | → 格式化清单 | 首帧预览；元数据含总时长/帧率 |
| `image_sequence_input` | `ImageSequenceInputNode` | 输入 | → 格式化清单 | 连续编号序列发现；也允许单张非序列图片（作为单帧序列） |
| `gif_input` | `GifInputNode` | 输入 | → 格式化清单 | 首帧预览；自身预览框直接播放 gif |
| `time_trim` | `TimeTrimNode` | 预格式化 | 清单→清单 | 仅视频；起点 % slider + 持续秒数；起点帧预览；同模式合成 |
| `frame_trim` | `FrameTrimNode` | 预格式化 | 清单→清单 | 起点 % slider + 持续帧数（int）；起点帧预览；同模式合成 |
| `crop` | `CropNode` | 预格式化 | 清单→清单 | 规格合成 + 预览链式处理 + 可视化裁剪（四条红线拖拽，结果缩略图实时预览，拖拽折叠为一条撤销） |
| `format` | `FormatNode` | 格式化 | 清单→序列 | 分辨率%；产物为图片序列（不含帧率信息）；帧滑动预览 |
| `brightness` | `BrightnessNode` | 一般处理 | 序列→序列 | 亮度 |
| `saturation` | `SaturationNode` | 一般处理 | 序列→序列 | 饱和度 |
| `hue` | `HueNode` | 一般处理 | 序列→序列 | 色相 |
| `color_balance` | `ColorBalanceNode` | 一般处理 | 序列→序列 | RGB 通道缩放 |
| `binarize` | `BinarizeNode` | 一般处理 | 序列→序列 | 二值化：阈值滑条 0–255，转灰度后按阈值输出纯黑/纯白（Alpha 保留）；帧滑条预览 |
| `grayscale` | `GrayscaleNode` | 一般处理 | 序列→序列 | 灰度化（R==G==B，Alpha 保留）；帧滑条预览 |
| `contrast` | `ContrastNode` | 一般处理 | 序列→序列 | 对比度调整（-100..100，Alpha 保留）；帧滑条预览 |
| `ping_pong` | `PingPongNode` | 序列处理 | 序列→序列 | 序列倒带（只倒序输出，不再自行追加；如需往复再接「序列相加」）；帧滑条预览 |
| `sequence_add` | `SequenceAddNode` | 序列处理 | 序列A/序列B→序列 | 序列相加：以 A 分辨率为基准缩放 B 后追加；缩放算法（最近邻/双线性/双三次/兰索斯）+ 缩放策略（拉伸/填充/适合，默认适合，未填满区域全透明黑）；帧滑条预览 |
| `sequence_trim` | `SequenceTrimNode` | 序列处理 | 序列→序列 | 序列截取：起始帧/结束帧（int 纯数值框）截取 [起始帧, 结束帧)；数值防呆（区间非法/越界报错）；帧滑条预览 |
| `gif_export` | `GifExportNode` | 输出 | 序列→ | 帧速/尺寸%/帧优化/透明优化（两个独立勾选）；运行写缓存 preview.gif，「导出…」弹框保存（默认 output.gif）；预览框 1:1（与图片1:1分辨率查看一致，按 GIF 原始尺寸显示） |
| `dither` | `DitherNode` | 一般处理 | 序列→序列 | 颜色深度节点（PS「存储为 Web 所用格式」式，不实现「可选择」）：降低颜色深度算法（可感知(自适应)/随样性(感知)/受限(Web)/灰度/黑白/Windows/Mac OS）+ 仿色算法（扩散/无仿色/图案/杂色）+ 颜色数 + 图案阈值图/均匀色阶；互斥控件置灰（颜色数仅可感知/随样性/灰度可用，阈值图/均匀色阶仅图案时可用）；黑白输出只有纯黑/纯白；Windows/Mac OS 走 data/palettes/ 系统色板 PNG（可替换）；帧滑条预览 |
| `sampling` | `SamplingNode` | 序列处理 | 序列→序列 | 抽帧：定义帧速/输出帧速（int，纯数值框，由用户输入）按比值抽帧（间隔=定义/输出，目标帧驱动，如 30→12 取源 0、2、5、8…）；输出 ≥ 定义时不抽帧；帧滑条预览 |
| `channel_split` | `ChannelSplitNode` | 一般处理 | 序列→红/绿/蓝/透明度四个序列 | RGBA 通道分离：四通道均以灰度图输出（R==G==B、不透明），透明度通道灰度值=原 alpha；多输出端口按端口名解析；帧滑条预览（首个通道） |
| `channel_merge` | `ChannelMergeNode` | 一般处理 | 红/绿/蓝/透明度四序列→序列 | RGBA 通道合并（与通道分离互逆）：每路输入取灰度值作为对应通道值，透明度通道未连接按不透明处理（alpha=255）；各通道长度/尺寸不一致、必填通道缺失或为空均报清晰中文错误；帧滑条预览 |
| `png_export` | `PngExportNode` | 输出 | 序列→ | 运行写缓存 preview_frames/；「导出…」弹框保存（默认前缀 sequence_，命名 sequence_0001.png…） |
| `palette_view` | `PaletteViewNode` | 分析 | 清单/序列→（无输出） | gif调色板查看：GIF 读颜色表条目（与元数据一致）、序列统计像素；>256 色报错不支持；禁视频 |
| `res1to1_view` | `ResolutionViewNode` | 分析 | 清单/序列→（无输出） | 图片1:1分辨率查看：完全按素材原始尺寸显示（不缩放不裁剪）；序列可滑条逐帧查看，GIF 直接播放动画（透明 GIF 走自定义播放器），框 = 素材像素尺寸；「透明背景」勾选后预览框改用绿幕/品红色（设置中可选，默认绿幕）便于观察透明通道 |

端口约定：`格式化清单`（MANIFEST，橙色）与 `序列图片`（SEQUENCE，蓝色）。连线时按端口类型校验：不同类型端口拒绝连接并提示「非法连接：端口类型不符」；执行时同样校验，报错原因明确为端口类型不符。
