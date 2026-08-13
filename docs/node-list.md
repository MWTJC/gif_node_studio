# 节点清单（30 个，`NODE_CLASSES` 顺序）

> 原文档章节：`TECHNICAL.md` 附录。

> 节点库除下列 30 个节点外，另有「背景」分组的**背景框**按钮（NodeGraphQt
> `BackdropNode`，`kind="backdrop"`）——它不是 StudioNode，不进 `NODE_CLASSES`，
> 无端口/参数/执行，仅作画布分组框；详见关键 ADR-0031。

| kind | 类 | 类别 | 输入→输出 | 说明 |
|---|---|---|---|---|
| `video_input` | `VideoInputNode` | 输入 | → 格式化清单 | 首帧预览；元数据含总时长/帧率 |
| `image_sequence_input` | `ImageSequenceInputNode` | 输入 | → 格式化清单 | 连续编号序列发现；也允许单张非序列图片（作为单帧序列） |
| `gif_input` | `GifInputNode` | 输入 | → 格式化清单 | 首帧预览；自身预览框直接播放 gif |
| `time_trim` | `TimeTrimNode` | 预格式化 | 清单→清单 | 仅视频；起点 % slider + 持续秒数；起点帧预览；同模式合成 |
| `frame_trim` | `FrameTrimNode` | 预格式化 | 清单→清单 | 起点 % slider + 持续帧数（int）；起点帧预览；同模式合成 |
| `crop` | `CropNode` | 预格式化 | 清单→清单 | 规格合成 + 预览链式处理 + 可视化裁剪（四条红线拖拽，结果缩略图实时预览，拖拽折叠为一条撤销）；纵横比下拉锁定裁剪框比例（自由/1:1/4:3/3:2/16:9/21:9/9:16，锁定时拖边/拖角/平移均维持比例，切换比例按中心与面积重投影） |
| `format` | `FormatNode` | 格式化 | 清单→序列 | 分辨率%；产物为图片序列（不含帧率信息）；帧滑动预览 |
| `brightness` | `BrightnessNode` | 一般处理 | 序列→序列 | 亮度 |
| `saturation` | `SaturationNode` | 一般处理 | 序列→序列 | 饱和度 |
| `hue` | `HueNode` | 一般处理 | 序列→序列 | 色相 |
| `color_balance` | `ColorBalanceNode` | 一般处理 | 序列→序列 | RGB 通道缩放 |
| `binarize` | `BinarizeNode` | 一般处理 | 序列→序列 | 二值化：阈值滑条 0–255，转灰度后按阈值输出纯黑/纯白（Alpha 保留）；帧滑条预览 |
| `grayscale` | `GrayscaleNode` | 一般处理 | 序列→序列 | 灰度化（R==G==B，Alpha 保留）；帧滑条预览 |
| `contrast` | `ContrastNode` | 一般处理 | 序列→序列 | 对比度调整（-100..100，Alpha 保留）；帧滑条预览 |
| `invert` | `InvertNode` | 一般处理 | 序列→序列 | 反相（RGB 各通道取 255−原值，如黑↔白、红↔青，Alpha 保留）；帧滑条预览 |
| `ping_pong` | `PingPongNode` | 序列处理 | 序列→序列 | 序列倒带（只倒序输出，不再自行追加；如需往复再接「序列相加」）；帧滑条预览 |
| `sequence_add` | `SequenceAddNode` | 序列处理 | 序列A/序列B→序列 | 序列相加：以 A 分辨率为基准缩放 B 后追加；缩放算法（最近邻/双线性/双三次/兰索斯）+ 缩放策略（拉伸/填充/适合，默认适合，未填满区域全透明黑）；帧滑条预览 |
| `sequence_trim` | `SequenceTrimNode` | 序列处理 | 序列→序列 | 序列截取：起始帧/结束帧（int 纯数值框）截取 [起始帧, 结束帧)；数值防呆（区间非法/越界报错）；帧滑条预览 |
| `resolution_align` | `ResolutionAlignNode` | 序列处理 | 序列A/序列B→序列B | 分辨率统一：以 A 分辨率为基准缩放 B（缩放算法/策略与「序列相加」一致；帧数不变）；供通道合并前对齐各通道分辨率；帧滑条预览 |
| `length_align` | `LengthAlignNode` | 序列处理 | 序列A/序列B→序列B | 序列长度统一：按 A 长度统一 B（B 短于 A 时按方式延长：循环复制按周期重复 [abc]→[abcab]，均匀采样重复帧均匀分布 [abcd]→[aabbccdd]、非整数倍如→[abbcdd]；B 长于 A 时截取前 len(A) 帧）；分辨率不变；供通道合并前对齐各通道长度；帧滑条预览 |
| `gif_export` | `GifExportNode` | 输出 | 序列→ | 帧速/尺寸%/帧优化/透明优化（两个独立勾选，**默认不勾选**）；「透明预览」勾选（纯显示，绿幕/品红/棋盘格背景，便于观察透明通道）；运行写缓存 preview.gif，「导出…」弹框保存（默认 output.gif）；预览框 1:1（与图片1:1分辨率查看一致，按 GIF 原始尺寸显示） |
| `dither` | `DitherNode` | 一般处理 | 序列→序列 | 颜色深度节点（PS「存储为 Web 所用格式」式，不实现「可选择」）：降低颜色深度算法（可感知(自适应)/随样性(感知)/受限(Web)/灰度/黑白/Windows/Mac OS）+ 仿色算法（扩散/无仿色/图案/杂色）+ 颜色数 + 图案阈值图/均匀色阶；互斥控件置灰（颜色数仅可感知/随样性/灰度可用，阈值图/均匀色阶仅图案时可用）；黑白输出只有纯黑/纯白；Windows/Mac OS 走 data/palettes/ 系统色板 PNG（可替换）；帧滑条预览 |
| `sampling` | `SamplingNode` | 序列处理 | 序列→序列 | 抽帧：定义帧速/输出帧速（int，纯数值框，由用户输入）按比值抽帧（间隔=定义/输出，目标帧驱动，如 30→12 取源 0、2、5、8…）；输出 ≥ 定义时不抽帧；帧滑条预览 |
| `channel_split` | `ChannelSplitNode` | 一般处理 | 序列→红/绿/蓝/透明度四个序列 | RGBA 通道分离：四通道均以灰度图输出（R==G==B、不透明），透明度通道灰度值=原 alpha；多输出端口按端口名解析；帧滑条预览（首个通道） |
| `channel_merge` | `ChannelMergeNode` | 一般处理 | 红/绿/蓝/透明度四序列→序列 | RGBA 通道合并（与通道分离互逆）：每路输入取灰度值作为对应通道值，透明度通道未连接按不透明处理（alpha=255）；各通道长度/尺寸不一致、必填通道缺失或为空均报清晰中文错误；帧滑条预览 |
| `alpha_split` | `AlphaSplitNode` | 一般处理 | 序列→透明度通道序列 | A通道提取：提取 alpha 通道为灰度序列（灰度值=原 alpha，与 RGBA 分离的透明度通道语义一致），但只物化 1 份缓存（RGBA 分离会同时物化红/绿/蓝/透明度 4 份）；帧滑条预览 |
| `alpha_merge` | `AlphaMergeNode` | 一般处理 | RGB序列/透明度通道→序列 | A通道合并（与 A通道提取 互逆）：RGB 序列保留彩色通道 + 透明度通道灰度值合成 RGBA；透明度通道长度自动对齐（短延长/长截取）、未连接按不透明处理；帧尺寸不一致报清晰中文错误；帧滑条预览 |
| `png_export` | `PngExportNode` | 输出 | 序列→ | 运行写缓存 preview_frames/；「导出…」弹框保存（默认前缀 sequence_，命名 sequence_0001.png…） |
| `palette_view` | `PaletteViewNode` | 分析 | 清单/序列→（无输出） | gif调色板查看：GIF 读颜色表条目（与元数据一致）、序列统计像素；>256 色报错不支持；禁视频 |
| `res1to1_view` | `ResolutionViewNode` | 分析 | 清单/序列→（无输出） | 图片1:1分辨率查看：完全按素材原始尺寸显示（不缩放不裁剪）；序列可滑条逐帧查看，GIF 直接播放动画（透明 GIF 走自定义播放器），框 = 素材像素尺寸；「透明背景」勾选后预览框改用绿幕/品红色或 PS 式棋盘格（设置中可选，默认绿幕）便于观察透明通道 |

端口约定：`格式化清单`（MANIFEST，橙色）与 `序列图片`（SEQUENCE，蓝色）。连线时按端口类型校验：不同类型端口拒绝连接并提示「非法连接：端口类型不符」；执行时同样校验，报错原因明确为端口类型不符。
