# 数据模型

> 领域模型集中在 `core/domain.py`，均为不可变描述符。

## `MediaManifest`（不可变 dataclass）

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

## `SequenceArtifact`（格式化解码产物）

`frames: tuple[str,...]`、`width`、`height`、`has_alpha`、`cache_dir`。
**不携带帧率/帧速信息**（用户需求，见关键 ADR-0036）：需要帧率工作的节点
（GIF 合成、抽帧）均由用户把帧速作为参数输入。

## `CropSpec.compose(inner)`

两个归一化裁剪合成（先应用 `self`，再在其区域内应用 `inner`）为一个等效规格：

```
left   = self.left   + inner.left   * (self.right - self.left)
top    = self.top    + inner.top    * (self.bottom - self.top)
right  = self.left   + inner.right  * (self.right - self.left)
bottom = self.top    + inner.bottom * (self.bottom - self.top)
```

## 清单 → 序列 → 产物（数据流转）

```mermaid
flowchart TB
    IN["输入节点：视频输入 / 静态图片序列输入<br/>GIF 输入 / ICO 输入"] --> M1["MediaManifest（格式化清单）<br/>kind · sources · start / end · crop<br/>scale_percent · range_mode · preview"]
    M1 --> TRIM["时间截取 / 帧位截取<br/>清单 → 清单（串行 compose_trim 合成窗口）"]
    TRIM --> M2["MediaManifest（窗口已合成）"]
    M2 --> FMT["格式化 FormatNode<br/>清单 → 序列（scale_percent 解码为 RGBA PNG 帧）"]
    GEN["空白序列 / 渐变色序列<br/>无输入直接产序列"] --> SA
    FMT --> SA["SequenceArtifact（序列图片）<br/>frames · width · height · has_alpha · cache_dir<br/>不携带帧率（ADR-0036）"]
    SA --> PROC["画面处理 / 序列处理 / 动效处理 / 通道处理<br/>序列 → 序列"]
    PROC --> SA2["SequenceArtifact（处理后的帧集）"]
    SA2 --> EXP["输出：GIF 合成 ×3 / WebP / APNG / ICO 合成<br/>序列 → 产物文件 + 格式化清单（GIF 文件）"]
    SA2 --> PNG["序列输出<br/>序列 → 帧文件目录"]
    EXP --> GIF["GIF 文件"]
    GIF --> OPT["GIF 优化（gifsicle）· GIF 优化分析<br/>清单 → 清单 / 只读分析"]
```

- `MediaManifest`（清单）只描述**从源取什么**：`sources` + 截取窗口 `start/end` + `crop` + `scale_percent` + `range_mode` + `preview`。预格式化节点只往清单里「合成」截取窗口，不解码帧。
- `SequenceArtifact`（序列）是已解码的 RGBA PNG 帧元组 + `width / height / has_alpha / cache_dir`，**不带帧率**（关键 ADR-0036）——需要帧速的节点（GIF 合成、抽帧、WebP/APNG 导出）由用户以参数给出或接「帧率」数值端口（ADR-0170）。
- 素材输入节点（视频 / 静态图片序列 / GIF）的产物是 `MultiOutput`：`格式化清单` 端口 + 数值端口（宽度 / 高度 / 帧率或基准帧率，值为 None 表示不可得，ADR-0169 / ADR-0171）。数值端口为无单位 `float`，来源是**源素材**（非格式化缩放/裁剪后的管线口径）；GIF 的「基准帧率」= 1000 ÷ 最短正帧延迟（估算口径）。
- 输出类节点把序列写成产物文件；`GIF 合成 ×3` 与 `ICO 合成` 另有 `格式化清单` 输出端口（清单的 `sources` 指向产物文件），供 `GIF 优化（gifsicle）` 与分析节点二次消费；三个 GIF 合成节点与 WebP / APNG 导出另有「帧率」数值输入端口（`PortDefinition.param="fps"`，连线覆盖「帧速」参数，ADR-0194）；尺寸类参数同样以数值输入端口驱动（「%」→ `size_percent` / `percent` / `scale_percent`，「宽度」「高度」→ gifski 指定宽高与生成型节点宽高，等值解释、越界由参数声明钳制，ADR-0193）。
