# 预览机制（清单携带预览图）

> 原文档章节：`TECHNICAL.md` §5。

## 输入节点：默认首帧预览

- `InputNode.execute` 调用 `backend.extract_first_frame(manifest)` 并把结果写入 `manifest.preview`：
  - `STATIC_SEQUENCE` → 直接引用 `sources[0]`（本身即图像）；
  - `ANIMATED_IMAGE` → PIL 取第 0 帧保存 RGBA PNG；
  - `VIDEO` → PyAV 解码第一帧保存 PNG。
- 预览图写入**该节点自己的缓存目录**（`backend.for_node(node_id)`）；清缓存后重跑即重建。

## 裁剪节点：预览链式处理

- `CropNode.execute` 调用 `backend.crop_preview(manifest, own)`：
  以 `manifest.preview`（若无则回退 `extract_first_frame`）为源，按自身裁剪参数生成处理示意图，
  并把结果写回 `manifest.preview`。因此「输入→裁剪→裁剪」时，第二个裁剪的预览基于第一个裁剪的预览（数据级累积）。
- **可视化裁剪（2026-08）**：`CropNode.create_panel()` 返回 `ParameterPanel(..., crop_overlay=True)`，
  预览区为 `CropOverlayWidget`（`nodes/crop_overlay.py`）——在源图上绘制四条红色裁剪线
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

## 帧滑动预览（格式化 / 序列往复 / 颜色深度 / 抽帧节点）

- `FormatNode`、`PingPongNode`（序列倒带）、`DitherNode`、`SamplingNode` 的 `create_panel()`
  返回 `ParameterPanel(..., scrub_frames=True)`，
  预览区下方有帧滑条 + 「帧 i/N」标签；无输出时禁用。
- UI 在步骤成功/单节点成功后，若结果为 `SequenceArtifact`，
  调用 `panel.set_sequence_frames(result.frames)` 喂入帧路径；拖动滑条即时切换预览帧。

## UI 预览路径优先级

```
node.preview_output（GIF 导出专用预览） → SequenceArtifact.frames[0] → MediaManifest.preview → MediaManifest.sources[0] → Path(.gif)
```

- 预览框固定为 **200×200（1:1）**，不随预览内容变化；显示内容大于预览框时保持纵横比缩小显示，小于等于预览框时原尺寸显示（`CheckerPreviewLabel` 适配模式，见下方 DPI 说明）。
  两个例外：**图片1:1分辨率查看**（`res1to1_view`）与 **GIF 合成节点**（`gif_export`）通过
  `ParameterPanel(..., preview_1to1=True)` 按素材原始像素尺寸 1:1 显示（GIF 合成产物
  `preview.gif` 的预览框 = 动画画布尺寸，不缩放；见关键 ADR-0040）。

## 预览框高 DPI 像素校正（ADR-0082）

- 模糊根源：QLabel 内建 `setPixmap` 把 pixmap 当「UI 元素」按逻辑单位绘制——
  256px 的图在 175% 屏幕被放大到 448 设备像素（1.75× 插值）→ 边缘模糊。
- 修复（`CheckerPreviewLabel` 自绘，最终策略）：**优先保证图片内容像素精准**
  ——1:1 内容按设备像素 1:1 绘制（物理÷当前 DPR 逻辑矩形，关平滑），与 100%
  屏渲染逐位相同；**预览框跟随图片**（框 = 物理÷当前 DPR 逻辑尺寸）。
- **跨屏重建**：窗口跨屏（显示器放大倍率变化）后，`MainWindow.event()` 拦截
  `ScreenChangeInternal`（该事件不转发 changeEvent，须在 event() 覆盖中拦截），
  250ms 防抖（≈鼠标松开后）按**窗口句柄实时 DPR** 重建全部 1:1 预览——嵌入
  代理的标签 `devicePixelRatioF()` 跨屏后实测不更新（重跑/refresh/update 无效），
  必须以窗口实时 DPR 显式传入（`refresh_preview_dpr` → `refresh_dpr`）。
- 棋盘格/背景/边框维持旧行为（棋盘格瓦片不设 DPR、逻辑平铺随 UI 缩放——用户
  实测任何缩放下都清晰，非本问题）；空载预览框固定 200×200（与原方案一致）。
- 适配模式（200×200 固定框）目标 = 固定框内 contain 逻辑矩形（默认不放大），
  平滑单轮设备分辨率缩放（替代旧的「先 scaled 再被 QLabel 放大」两轮插值）。
- **滑条帧状态与预览内容强一致**（关键 ADR-0057）：
  `ui._feed_sequence_frames` 对不携带帧的结果（1:1 查看节点改显 GIF/视频清单项等）
  统一 `panel.set_sequence_frames([])` 清空滑条——先预览序列、再浏览清单项时
  不再「串台」（旧序列帧残留、拖动滑条混入上一轮帧）。

## 透明背景底纹（绿幕 / 品红 / 棋盘格）

- 「透明背景」/「透明预览」勾选（1:1 查看节点与 GIF 合成节点的纯显示选项）后，
  预览框底纹由设置管理器「透明背景色」决定（`view/alpha_bg`，见
  关键 ADR-0050）：
  - **绿幕 / 品红**：样式表纯色背景（存储值即 CSS 色值）；
  - **棋盘格**（2026-08 新增，关键 ADR-0057）：
    `CheckerPreviewLabel` 以**固定 8px 格子**平铺（白/浅灰 `#FFFFFF`/`#C8C8C8`），
    图样尺寸**不受预览框尺寸与长宽比影响**（200×200 固定框与 1:1 大画布格子一致）。
- 透明像素直接透出底纹：静态图（QLabel pixmap）、GIF 动画（QMovie）与自定义
  播放器（`GifPreviewPlayer` RGBA 帧）路径均生效。

## 截取节点：起始帧预览

- `TimeTrimNode` / `FrameTrimNode` 运行后（**无需下游格式化**），`backend.extract_start_frame(manifest)`
  物化截取起点帧并写入 `manifest.preview`，预览框直接显示起点帧：
  - time 模式（视频）→ PyAV seek 到起点秒解码；
  - frame 模式：静态序列直接引用 `sources[index]`；GIF 用 PIL `seek(index)`；
    视频按帧号换算秒后 seek 解码。
- 尽力而为：提取失败返回 `None`，保留上游预览不中断运行。
- 语义一致性：下游裁剪节点会基于该起点帧做链式预览，与解码范围一致。

## gif 输入节点：自身预览框直接播放 gif

- `manifest.preview` 仍为首帧静态 PNG（供下游裁剪示意/格式化前预览）；
- 但 `ui.preview_path_for_node` 对 `gif_input` 节点特判：其**自身预览框**直接显示源 gif
  （`QMovie` 播放动画），而非首帧静态图。源 gif 是用户文件，不参与缓存清理。
