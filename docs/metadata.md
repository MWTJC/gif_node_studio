# 元数据展示规则（`media/media_info.py` 的 `describe_output`）

> 原文档章节：`TECHNICAL.md` §8。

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
- `SequenceArtifact`：帧数、尺寸、是否含透明通道（**不含帧率**，见关键 ADR-0036）。
