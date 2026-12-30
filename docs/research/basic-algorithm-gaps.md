# 基本图形算法缺口与首批 5 项设计（评审稿）

> **状态：前 5 条已落地（2026-12-30，ADR-0181）；其余 12 条待定。**
>
> 需求来源：2026-12-30 用户问「还有哪些基本级图形算法节点列表里没有？如高斯模糊、高通低通、锐化等」，
> 并对盘点结果拍板：**先按最靠前的 5 条进行，其他先记录待定**。
>
> 盘点基础：`NODE_CLASSES` 实用 62 个节点（`uv run` 实跑 `node_definitions()` 逐条核对，
> 见 [节点清单](../nodes/README.md)）+ 本次刚拍板的 [形态学运算 9 项](morphology-ops-design.md)。

## 0. 结论速览

- **首批 5 项**（拍板顺序＝下表顺序）：
  1. **高斯模糊**（缺普通模糊，只有保边平滑）
  2. **混合模式**（序列叠加只有 alpha 覆盖，没有混合算子）
  3. **曲线 Curves**（色阶只有黑场/白场/伽马，做不出 S 曲线）
  4. **锐化 USM**（无锐化；研究存档已实测裸锐化会放大过冲）
  5. **高反差保留 / 高通**（低通＝高斯模糊，只需补高通）
- **建议实现顺序（按依赖与成本，不是优先级）**：高斯模糊 → 混合模式 → 锐化 USM → 高反差保留 → 曲线。
  高反差保留要叠回原图必须先用混合模式（叠加 / 柔光）；曲线要先做曲线编辑控件，UI 成本最高，放最后。
- **节点数变化**：新增 3 个节点（高斯模糊 / 锐化 / 高反差保留）+ 曲线（第 4 个）＝ 62 → 66；
  混合模式是给「序列叠加」**扩参数**（节点数不变）。文档计数四处同步（`docs/nodes/README.md`、
  分类页标题、`docs/nodes/sequence.md` 行）。
- **其余 12 条缺口记录待定**（§4），本轮不做。

## 1. 现状盘点（已覆盖 / 参数内覆盖 / 缺）

已覆盖（不重复建）：

| 域 | 节点 |
|---|---|
| 色调与色彩 | 亮度调整、对比度调整、饱和度调整、色相/饱和度、色彩平衡调整、色阶（黑白场 + 伽马 + 输出色阶）、反相、灰度化、二值化（全局阈值） |
| 抠像 | 超级键、颜色键（均带边缘腐蚀 px，ADR-0154） |
| 空间域 | 保边平滑（Kuwahara / 双边）、中值去斑（中值 / Despeckle）、形态学运算（本次 9 项） |
| 几何 | 旋转、画面翻转、画面裁剪（1:1 可视化）、百分比缩放、纵横比挤压、平移滚动 |
| 量化与输出 | 颜色量化（IM，含 posterize / ordered dither）、颜色深度（过时）、半调网点、像素放大、3 条 GIF 合成、GIF 优化、WebP/APNG/PNG/ICO 导出 |
| 帧与通道 | 序列截取 / 剃刀 / 相加 / 叠加 / 对齐 / 倒带、抽帧、帧差静止保持、帧冻结、通道拆分合并、A 通道提取合并 |
| 分析 | 调色板查看、1:1 分辨率查看、GIF 优化分析、ICO 分辨率查看、伪影诊断 |

参数内已覆盖、不算缺：色调分离（颜色量化的 `posterize_levels`）、抖动（dither / ordered）、去色（灰度化）、
伽马（色阶）、负片（反相）、提亮/压暗（亮度/色阶）。

**缺** → 首批 5 项（§2）+ 待定 12 项（§4）。

## 2. 首批 5 项设计草案

统一约定（沿用作者指南）：`序列图片 → 序列图片`；逐帧运算走 `_wand_alpha_safe_filter`（Alpha 摘出 / 回填）
或 numpy 向量化；产物 `_job_dir` + `_parallel_pil_export`；参数非法抛中文 `ValueError`；
`panel=PanelSpec(scrub_frames=True)`；help 只写「输入→输出 + 每个参数一句直观效果」。

### 2.1 高斯模糊 `gaussian_blur` / `GaussianBlurNode` / 序列处理

- **定位**：普通低通模糊（可调半径）。现有 `edge_smooth` 是保边平滑（Kuwahara/双边），**不是模糊**——
  会糊边的那种柔和虚化、柔光底、高反差保留的底图都没有节点。四个空间清理节点同族（都在序列处理）。
- **参数**：`sigma` FloatParam（标签「模糊半径 px」，0.1–20.0，默认 1.0）→ `frame.gaussian_blur(radius=0.0, sigma=sigma)`
  （wand `Image.gaussian_blur(radius=0.0, sigma=0.0, channel=None)`，IM `-gaussian-blur`）。
- **Alpha**：`_wand_alpha_safe_filter` 原样保留（与其它空间算子一致；模糊不参与 alpha）。
- **help**：「模糊半径：越大越虚」；「输出图片序列」。
- **验收**：纯色图逐像素不变；单像素亮点：中心变暗、四邻变亮（能量守恒方向）；sigma 大 → 扩散范围大；
  帧数 / 尺寸 / 命名不变；sigma<0.1 中文报错；Alpha 逐像素不变；`scrub_frames`。

### 2.2 混合模式 `blend`（扩展 `sequence_overlay`，不新建节点）/ 序列处理

- **定位**：现有「序列叠加」只有 `Image.alpha_composite`（alpha 覆盖），没有混合算子——做不了
  「正片叠底上阴影 / 滤色提亮 / overlay 叠细节（高反差保留）/ difference 对比」。扩展既有节点的
  下拉参数即可（同「中值去斑 / 形态学运算」的算法下拉先例，ADR-0137），**不新建节点**。
- **参数（options.BLEND_MODE 唯一源头，`ChoiceParam("blend", "混合模式")`）**：
  默认 `正常（覆盖）` = 现状；其余 10 项：正片叠底 multiply、滤色 screen、叠加 overlay、柔光 soft_light、
  强光 hard_light、差值 difference、排除 exclusion、变亮 lighten、变暗 darken、相加（线性减淡）plus。
  （均对应 wand `COMPOSITE_OPERATORS`（IM7）里的算子名：`multiply / screen / overlay / soft_light /
  hard_light / difference / exclusion / lighten / darken / plus`；PS / AE 用户熟悉的命名做显示标签。）
- **实现**：`overlay_sequences(..., blend=...)` 扩参数；`blend == "over"` 走现有 `Image.alpha_composite`
  **逐像素不变**（硬回归门槛）；其余走 Wand `composite(image=B, operator=<im_name>)` 或 numpy 逐通道，
  实现前探针确认 IM 混合算子对带 Alpha 的 A/B 的语义（**验证项 V1**）。
- **Alpha 规则（设计口径）**：输出 Alpha = A 的 Alpha（B 按自身 Alpha 参与混色）；B 透明处逐通道等于 A。
- **旧存档**：新增 `blend` 缺失走默认「正常（覆盖）」（ADR-0080 新增参数自动兼容）→ 旧存档行为不变。
- **验收**：`blend=正常` 与现状逐像素一致；正片叠底 + 纯白 B ⇒ 结果 = A；滤色 + 纯黑 B ⇒ 结果 = A；
  差值 + 同图 ⇒ 纯黑（不透明处）；变亮 ⇒ 逐通道 = max(A,B)；变暗 ⇒ min(A,B)；每个模式断言 A 的 Alpha 保留。

### 2.3 曲线 `curves` / `CurvesNode` / 画面处理

- **定位**：任意色调映射（S 曲线、提亮中间调压暗两端、局部拉对比）。色阶只有「黑白场 + 单一伽马」，
  做不出 S 曲线；PS/GIMP 的曲线是第三个常用分级工具。**独立节点**（参数是曲线本身，与色阶不共参数）；
  点运算（逐像素查表），与色阶同属**画面处理**（`PROCESS`）分类。
- **参数**：接管型参数 `curve`（`TakeoverParam` 子类 `CurveParam`，值 = 归一化控制点列表
  `[[x, y], ...]`，`0..1`；带默认值参与存档，先例：`RazorCutParam`/`CropOverlayParam`）+ 面板 `PanelSpec`。
  曲线画布控件 `CurveEditorWidget`（新文件 `nodes/curve_editor.py`，`widget_factory` 工厂）：网格 + 控制点折线
  （GIMP 式分段三次贝塞尔，允许过冲——ADR-0182 由 PCHIP 改）+ 点击/双击加点 / 拖拽 / 右键删点 + `values()/set_values()` /
  `changed` / `gesture_begin/end` 接管契约。端点 x 固定 0 与 1（y 可调＝黑白场），中间点 x 严格递增。
- **实现**：`curves_sequence(workspace, progress, artifact, *, points)`：把控制点插值成 256 级 LUT（GIMP 式分段三次贝塞尔，允许过冲；ADR-0182 修订）→
  numpy 查表（RGB 三通道共用一条曲线；Alpha 不动）→ `_parallel_pil_export`；v1 不做分通道曲线。
- **验收**：恒等曲线 `[(0,0),(1,1)]` 逐像素不变；单点 `(0.5, 0.75)`：中间调提亮、0 与 1 两端不动、LUT 单调；
  拖拽折叠为一条撤销（`gesture_begin/end` 契约）；旧存档缺 `curve` → 恒等曲线；Alpha 逐像素不变；
  非法点（x 非递增 / 越界）中文报错。
- **成本注**：后端 LUT 很轻，工作量集中在曲线控件（绘制 / 命中 / 撤销折叠）；这也是它排在实现顺序最后的原因。

### 2.4 锐化（USM）`unsharp_mask` / `UnsharpNode` / 序列处理

- **定位**：非锐化掩模（USM）锐化——PS「USM 锐化」三件套（数量 / 半径 / 阈值）。现有无任何锐化节点。
- **参数**：`amount` FloatParam（「数量 %」，0–300，默认 100）→ IM amount = amount/100；
  `radius` FloatParam（「半径 px」，0.1–20.0，默认 1.0）→ `unsharp_mask(radius=0.0, sigma=radius, …)`；
  `threshold` IntParam（「阈值」，0–255，默认 0）。wand `Image.unsharp_mask(radius=0.0, sigma=1.0, amount=1.0,
  threshold=0.0, channel=None)`（IM `-unsharp`）。
- **⚠ 口径提醒（写进 help）**：研究存档 [gif-source-artifacts §5](gif-source-artifacts-and-node-candidates.md)
  已实测裸锐化把过冲放大（FFmpeg unsharp +121% / IM sharpen +131%）：**先做去白边 / 降噪再锐化**；
  help 要写「先清理画面再锐化，否则原有白边会被放大」。
- **Alpha**：`_wand_alpha_safe_filter` 原样保留。
- **验收**：数量 0 ⇒ 恒等；纯色图不变；强边缘两侧对比度上升（亮侧更亮、暗侧更暗）；threshold 调到高值后
  平坦区不变；带过冲的缝图断言「过冲放大」（与归档口径一致，作为警示证据）；
  amount/radius 越界中文报错；Alpha 逐像素不变。

### 2.5 高反差保留 `high_pass` / `HighPassNode` / 序列处理

- **定位**：PS「高反差保留」——`输出 = 128 + (原图 − 高斯模糊(半径))`，中灰 128 为基线，只留高频细节。
  典型用法：接「混合模式=叠加/柔光」叠回原图＝锐化（PS 手法）；或当细节蒙版/线稿提取。
  **低通不建节点**（＝2.1 高斯模糊）；本节点只做高通。
- **依赖**：要叠回原图，必须先有 2.2 混合模式（实现顺序里排在其后）。
- **参数**：`radius` FloatParam（「半径 px」，0.1–20.0，默认 1.0）。
- **实现**：Wand clone → `gaussian_blur(0, radius)` → 与原图逐通道相减 + 128 并裁剪到 0–255（numpy 或
  `composite(operator="difference")`+偏移，实现前定）；Alpha 原样。
- **验收**：纯色图 ⇒ 全 128；强边两侧一侧 >128、一侧 <128；半径越小只留越细的细节；
  与「高斯模糊节点 + 差值 + 128 偏移」数值一致；Alpha 逐像素不变；radius 非法中文报错。

## 3. 实现顺序与依赖

| 序 | 项 | 依赖 | 新增节点 | 主要成本 |
|---|---|---|---|---|
| 1 | 高斯模糊 | — | +1 | 低（IM 原生单调用，同 edge_smooth 骨架） |
| 2 | 混合模式 | — | 0（扩 `sequence_overlay`） | 中（IM 混合算子 + Alpha 语义探针） |
| 3 | 锐化 USM | — | +1 | 低（IM 原生单调用） |
| 4 | 高反差保留 | 2（叠回原图要混合模式） | +1 | 低（高斯模糊 + 差值） |
| 5 | 曲线 | — | +1 | 中高（曲线编辑控件是新 UI 组件） |

每项都走作者指南七步（后端 → 转发 → 节点类 → 注册 → 测试 → 文档四件套 → 收尾），
各自一个新 ADR；节点计数 62 → 66 分四次更新。

## 4. 待定清单（本轮不做，先记录）

| 算法 | 最近现有节点 | 备注 |
|---|---|---|
| 边缘检测（Sobel / Canny） | 形态学梯度（本次）只给基础轮廓 | 要双阈值滞后 / 高斯底；IM 卷积核可做 Sobel |
| 色温 / 色调（白平衡） | — | wand `white_balance()` 有；或通道增益 |
| 曝光 | 亮度 / 色阶 | 线性曝光 vs gamma 亮度；可与白平衡合节点 |
| 亮度键（Luma Key） | 超级键 / 颜色键（色度键） | 抠黑 / 抠白素材；numpy 门限同色键骨架 |
| 噪点 / 颗粒 | — | 高斯 / 均匀 / 单色；GIF 抖动前打散用 |
| 马赛克 / 像素化（块平均） | 像素放大、半调网点 | numpy 块平均 |
| 透视 / 倾斜 / 波浪变形 | 旋转 / 翻转 / 裁剪 / 纵横比挤压 | IM distort / 透视变换 |
| 自适应阈值 | 二值化（全局阈值） | wand `adaptive_threshold(width, height, offset)` |
| 自动色阶 / 直方图均衡 | 色阶（手动） | numpy 直方图映射 |
| 运动模糊 / 径向模糊 / 盒式模糊 | 高斯模糊（本次） | wand `motion_blur` 有，其余后议 |
| 阴影 / 高光、HDR 基调映射 | 色阶 / 曲线（本次） | — |
| PS 分离混合（颜色 / 明度 / 色相 / 饱和度） | 混合模式（本次） | 等混合模式落地后再看是否补 |

## 5. 取证来源

- wand 0.7.2 `wand/image.py`：`gaussian_blur(radius, sigma, channel)`、`unsharp_mask(radius, sigma, amount,
  threshold, channel)`、`function(...)`、`evaluate(...)`、`white_balance()`、`adaptive_threshold(width,
  height, offset)`、`motion_blur(...)`、`composite(image, operator=...)` 与 `COMPOSITE_OPERATORS`（IM7 分支含
  `multiply / screen / overlay / soft_light / hard_light / difference / exclusion / lighten / darken / plus`）。
- ImageMagick Examples — Morphology / Convolution（形态学与卷积算子语义）：https://usage.imagemagick.org/
- 项目内：[源侧伪影调查](gif-source-artifacts-and-node-candidates.md) §5（裸锐化放大过冲的实测数据、N5 锐化条目）、
  [形态学运算节点设计](morphology-ops-design.md)、[作者指南](../node-authoring-guide.md)。
