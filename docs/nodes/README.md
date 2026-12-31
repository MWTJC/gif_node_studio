# 节点清单（68 个）

> 唯一注册表 `NODE_CLASSES`（`nodes/registry.py`）共 68 个具体节点类。节点库除下列 68 个外，另有「背景」分组的**背景框**按钮（NodeGraphQt `BackdropNode`，`kind="backdrop"`）——它不是 StudioNode，不进 `NODE_CLASSES`，无端口/参数/执行，仅作画布分组框。
>
> 本文按 `NodeCategory` 分为 10 类：**节序 = 节点库面板的分组顺序**（`ui/ui.py` 迭代 `NodeCategory`），**节内行序 = `NODE_CLASSES` 注册顺序**。列口径：`kind` = 存档/预设里的类型键；`类` = 实现类；`名称` = 节点标题（节点面板与节点库显示名；节点名/参数名与代码一致，见关键 ADR-0051）；`端口（入 → 出）` 取自 `NodeDefinition` 的端口名（多端口按声明顺序列出，`—` = 无端口）；`说明`。

## 分类总览

| 分类 | 节点数 | 端口（入 → 出） | 本类做什么 |
|---|---|---|---|
| [输入](input.md) | 6 | — → 格式化清单 / 序列图片（+ 数值端口） | 产源：4 个输入节点输出 `格式化清单`（视频 / 图片序列 / GIF / ICO），空白序列与渐变色序列直接输出 `序列图片`；视频 / 图片序列 / GIF 输入另输出数值端口（宽度 / 高度 / 帧率；GIF 为基准帧率，ADR-0169 / ADR-0171）；空白序列 / 渐变色序列另有「宽度」「高度」数值输入端口（ADR-0193）。 |
| [预格式化](preformat.md) | 2 | 格式化清单 → 格式化清单 | 解码前设定截取窗口（时间 / 帧位），多级串行合成（见[规格合成语义](../spec-composition.md)）。 |
| [格式化](format.md) | 1 | 格式化清单（+ % 数值端口） → 序列图片 | 全图唯一的「清单 → 序列」解码口：把清单解成 RGBA PNG 帧，按 `scale_percent` 解码分辨率。 |
| [序列处理](sequence.md) | 19 | 序列图片 → 序列图片（+ 取尺寸：序列图片 + 宽度 / 高度数值） | 帧集合运算：截取 / 剃刀 / 相加 / 叠加 / 对齐 / 抽帧 / 空间域清理 / 像素放大 / 半调 / 帧冻结 + 取尺寸（原样透传并输出宽度/高度数值，ADR-0202）。 |
| [画面处理](process.md) | 19 | 序列图片（+ % 数值端口：百分比缩放） → 序列图片 | 逐帧像素运算：色彩 / 几何 / 抠像 / 裁剪 / 缩放 / 颜色量化（含已过时的「颜色深度」）。 |
| [动效处理](motion.md) | 1 | 序列图片 → 序列图片 | 平移滚动：逐帧几何变换 + 帧数重排。 |
| [通道处理](channel.md) | 4 | 序列图片 ↔ R / G / B / A | RGBA / A 通道的拆分与合并（多输出端口按端口名取分支）。 |
| [输出](output.md) | 9 | 序列图片（+ 帧率 / % / 宽度 / 高度数值端口）/ 格式化清单 → 格式化清单（成品文件清单） | 导出终端：3 个 GIF 合成（只输出 `格式化清单`，另有「帧率」数值输入端口，连线覆盖「帧速」参数，ADR-0170；GIF 合成 / GIF 合成（FFmpeg）另有「%」、gifski 另有「宽度」「高度」数值输入端口，等值覆盖尺寸参数，ADR-0193；WebP / APNG 亦有「帧率」「%」，ADR-0194）、GIF 优化（`清单 → 清单`）、WebP / APNG（输出 `格式化清单` 成品文件清单，ADR-0187）、「序列输出」（原格式化 PNG 输出，无输出端口，ADR-0189）、ICO 合成（8 个尺寸输入，仅输出 `格式化清单` 尺寸帧清单，ADR-0188）、「输出到路径」（`格式化清单 / 序列图片 → —`，CLI 触发节点，ADR-0189）。 |
| [分析](analysis.md) | 5 | 格式化清单 / 序列图片 → — | 无输出端口，只出元数据与预览视图（`AnalysisResult`）；常接在合成 / 优化之后目检产物。 |
| [数值](number.md) | 2 | — → 数值 / 数值 → 数值 | 数值常数与数值运算（加/减/乘/除以/取模/最小/最大），供素材数值端口与参数输入端口之间的计算链路（ADR-0168 / ADR-0170 / ADR-0193）。 |

## 高频节点参数对照

> **「高频」口径**：`src/gif_node_studio/node_presets/` 下 6 份随包预设里各 `type_` 的出现次数——空白序列 17、分辨率统一 16、颜色量化（IM）6、A 通道合并 4、GIF 合成 4、视频输入 4、格式化 4、平移滚动 3、画面裁剪 3、GIF 优化（gifsicle）3、抽帧 3、GIF 优化分析 3、渐变色序列 2、帧差静止保持 2、时间截取 2（其余至多 1 次）。
>
> 下图只对照最容易混的一组：**颜色量化 → 三条 GIF 合成路线 → gifsicle 后处理**。三个合成节点都是「序列 → GIF」，但参数集互不相同；**帧速 `fps` 必须由合成节点显式给出**（`SequenceArtifact` 不携带帧率，关键 ADR-0036），或由「帧率」数值输入端口连线覆盖（ADR-0170）。括号内为默认值。

```mermaid
flowchart TB
    subgraph Q["① 量化（可选，序列 → 序列）"]
        CQ["颜色量化（IM） color_quantize<br/>colorspace 量化色彩空间<br/>colors 2–256（256）· treedepth 0–8<br/>dither 扩散 | Riemersma | 无仿色<br/>use_ordered + ordered_map + levels<br/>posterize_levels 0–256（0=关）"]
    end
    subgraph G["② 合成（三选一，序列 → 产物 + 格式化清单）"]
        direction TB
        G1["GIF 合成 gif_export — wand 原样合成<br/>fps 0.1–100（12）· size_percent 1–100（100）<br/>transparent_preview（纯显示）"]
        G2["GIF 合成（FFmpeg） gif_export_ffmpeg<br/>fps · size_percent · max_colors 3–256（256）<br/>stats_mode full | diff | single · dither · bayer_scale 0–5<br/>diff_mode 帧优化（默认开）"]
        G3["GIF 合成（gifski） gif_export_gifski<br/>fps · quality / motion_quality / lossy_quality 1–100<br/>out_width / out_height 0=跟随输入 · fast_mode<br/>repeat -1 | 0 | N · bounce · fixed_color · matte"]
        G1 ~~~ G2 ~~~ G3
    end
    subgraph O["③ 后处理（清单 → 清单）"]
        GO["GIF 优化（gifsicle） gif_optimize<br/>optimize 无 | O1 | O2 | O3（默认 O3）<br/>lossy 0–200（0=关）<br/>recolor + colors 2–256 + color_method + dither<br/>colormap · careful 兼容模式"]
    end
    CQ --> G1
    CQ --> G2
    CQ --> G3
    G1 --> GO
    G2 --> GO
    G3 --> GO
```

- **分辨率统一 / 空白序列**高频是因为多输入节点（序列相加 / 叠加 / 通道合并）要对齐基准：空白序列当基准序列，分辨率统一把待处理序列拉到基准尺寸（参数只有 `resample` 缩放算法与 `strategy` 缩放策略）。
- **颜色量化（IM）** 只做共享调色板量化（`序列 → 序列`），不改帧数 / 尺寸；**GIF 合成**（wand）是「原样合成」，不做量化——颜色数由上游决定，所以「颜色量化 → GIF 合成」是最短的确定性链路。
- **GIF 合成（FFmpeg）** 自带 palettegen/paletteuse：`stats_mode` 整段统计共享调色板 + `diff_mode` 编码时帧优化；**GIF 合成（gifski）** 每帧独立调色板，质量拆成 `quality / motion_quality / lossy_quality` 三轴。
- **GIF 优化（gifsicle）** 是文件级后处理（输入 `格式化清单`，输出仍是清单）：`optimize` 四级、`lossy` 0–200、`recolor` + `colors / color_method / dither`、`colormap` 固定色板；`lossy` 与 `colors` 不可逆，重复优化累积伪影。

## 端口约定

多输入处理节点**第一输入端口**承载待处理 / 主序列，与单输入节点一致不显示端口名；其余输入端口按作用命名（分辨率源 / 长度源 / 追加物 / 叠加物）。

端口类型有三种：`格式化清单`（MANIFEST，红橙）、`序列图片`（SEQUENCE，蓝）与`数值`（NUMBER，紫）。连线时按端口类型校验：不同类型端口拒绝连接并提示「非法连接：端口类型不符」；执行时同样校验，报错原因明确为端口类型不符。

**数值端口与参数覆盖**：`PortDefinition(..., param="fps")` / `param="size_percent"` 的数值输入端口连线优先于面板参数值——连线有值时**等值**覆盖该参数（50 = 50%，不做比例换算；越界钳制到参数声明范围——尺寸类参数上限 100，超过钳 100 是预期设计；非法值报错），未连接/端口值为 `None` 时回落面板参数；接线时该参数行置灰并在悬停提示说明，断开连线恢复（ADR-0170 / ADR-0193）。负数端口值由参数声明下限兜底（数值节点 / 数值端口不做非负限值，ADR-0193）。数值端口承载无单位 `float`；素材输入节点的数值输出为**源素材**口径（非格式化/缩放后的管线口径）。
