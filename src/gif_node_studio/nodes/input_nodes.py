"""输入类节点：视频/图片序列/GIF 文件输入 + 空白序列 + 渐变序列。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..core.domain import MediaKind, MediaManifest, MultiOutput
from ..media.backend import MediaBackend
from ..media.media_info import (
    default_describe_output,
    format_number,
    gif_source_metrics,
    image_source_metrics,
    video_source_metrics,
)
from ..media.sequence import discover_numbered_sequence
from .definitions import (
    ColorParam,
    FloatParam,
    GifFileParam,
    IcoFileParam,
    ImageFileParam,
    IntParam,
    NodeCategory,
    NodeDefinition,
    PanelSpec,
    PortDefinition,
    PortType,
    VideoFileParam,
)
from .icon_resource import category_icon
from .metadata_spec import MANIFEST_META, SEQUENCE_META
from .node_base import StudioNode
from .parameter_panel import ParameterPanel


def _manifest_output(
    manifest: MediaManifest,
    metrics: dict[str, float | int | None],
    metadata: dict[str, str],
) -> MultiOutput:
    """输入节点产物（ADR-0169）：清单端口 + 数值端口（值为 None 表示不可得）。"""
    ports: dict[str, Any] = {"格式化清单": manifest, **metrics}
    return MultiOutput(ports, metadata=metadata)


def _describe_manifest_output(output: Any) -> dict[str, Any]:
    """输入节点元数据：解包清单端口走默认清单摘要，再合并数值端口的可读摘要。

    返回值由 MultiOutput 承载（清单 + 数值端口）后，默认引擎会按端口名加前缀
    展开、与 MANIFEST_META 基础字段漂移；这里显式解包还原清单摘要并追加数值。
    """
    if isinstance(output, MultiOutput):
        manifest = output.ports.get("格式化清单")
        info = default_describe_output(manifest) if isinstance(manifest, MediaManifest) else {}
        info.update(output.metadata or {})
        return info
    return default_describe_output(output)


def _fps_text(fps: float | None) -> str:
    return f"{format_number(fps)} fps" if fps is not None else "—"


def _size_text(width: float | int | None, height: float | int | None) -> str:
    return f"{width} × {height}" if width is not None and height is not None else "—"


class VideoInputNode(StudioNode):
    """视频输入。

    处理：MediaManifest(MediaKind.VIDEO, (path,)) 构造 + backend.extract_first_frame（首帧预览）
    参数：path（VideoFileParam 文件选择行，默认空）
    组件：无增量（默认预览框）
    数值输出（ADR-0169）：宽度/高度/帧率（media_info.video_source_metrics，仅读流头不解码）
    """

    NODE_NAME = "视频输入"

    # 输入节点同族默认：清单产物 → 基础两项，文件探测项运行时追加（ADR-0142）。
    METADATA_SPEC = MANIFEST_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "video_input", self.NODE_NAME, NodeCategory.INPUT,
                keywords=('素材', 'mp4', 'mov', 'video', '导入'),
                icon=category_icon(NodeCategory.INPUT, "mdi.file-video"),
                outputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("宽度", PortType.NUMBER, show_name=True),
                    PortDefinition("高度", PortType.NUMBER, show_name=True),
                    PortDefinition("帧率", PortType.NUMBER, show_name=True),
                ),
                params=(VideoFileParam("path", "视频文件", default=""),),
            ),
            help=(
                "选择单个视频文件\n"
                "输出格式化清单（预览为首帧）\n"
                "另输出数值端口：宽度/高度/帧率（供数值运算或帧率输入端口使用）"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输入节点产物为 MultiOutput（清单 + 数值端口）：解包清单摘要并合并数值。"""
        return _describe_manifest_output(output)

    @classmethod
    def execute(cls, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> MultiOutput:
        path = params.get("path", "")
        if not path:
            raise ValueError("请选择输入文件")
        manifest = MediaManifest(MediaKind.VIDEO, (str(Path(path)),))
        # 默认截取第一帧作为后续节点（格式化解码前）的预览图。
        manifest = replace(manifest, preview=backend.extract_first_frame(manifest))
        metrics = video_source_metrics(path)
        return _manifest_output(
            manifest,
            {"宽度": metrics["width"], "高度": metrics["height"], "帧率": metrics["fps"]},
            {"尺寸": _size_text(metrics["width"], metrics["height"])},
        )




class ImageSequenceInputNode(StudioNode):
    """静态图片序列输入。

    处理：discover_numbered_sequence 源发现（回退单张）→ MediaManifest(STATIC_SEQUENCE)
          + backend.extract_first_frame（首帧预览）
    参数：path（ImageFileParam 文件选择行，默认空）
    组件：无增量（默认预览框）
    数值输出（ADR-0169）：宽度/高度（首图尺寸；静态序列无时基，不提供帧率）
    """

    NODE_NAME = "静态图片序列输入"

    # 输入节点同族默认：清单产物 → 基础两项，文件探测项运行时追加（ADR-0142）。
    METADATA_SPEC = MANIFEST_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "image_sequence_input", self.NODE_NAME, NodeCategory.INPUT,
                keywords=('png', 'jpg', '帧序列', 'image', 'sequence'),
                icon=category_icon(NodeCategory.INPUT, "mdi6.image-multiple"),
                outputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("宽度", PortType.NUMBER, show_name=True),
                    PortDefinition("高度", PortType.NUMBER, show_name=True),
                ),
                params=(ImageFileParam("path", "序列首图", default=""),),
            ),
            help=(
                "选择编号图片序列的首张（如 abc_0001.png）并自动识别整段；\n"
                "也可选单张图片作为单帧序列\n"
                "输出格式化清单（预览为首帧）\n"
                "另输出数值端口：宽度/高度（首图尺寸）"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输入节点产物为 MultiOutput（清单 + 数值端口）：解包清单摘要并合并数值。"""
        return _describe_manifest_output(output)

    @classmethod
    def execute(cls, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> MultiOutput:
        path = params.get("path", "")
        if not path:
            raise ValueError("请选择输入文件")
        try:
            sources = tuple(str(item) for item in discover_numbered_sequence(path))
        except ValueError:
            # 允许单张非序列图片输入：文件名不以数字序号结尾时，
            # 把所选图片本身作为单帧序列（单帧同样走格式化/下游节点）。
            sources = (str(Path(path)),)
        manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, sources)
        # 默认截取第一帧作为后续节点（格式化解码前）的预览图。
        manifest = replace(manifest, preview=backend.extract_first_frame(manifest))
        metrics = image_source_metrics(sources[0])
        return _manifest_output(
            manifest,
            {"宽度": metrics["width"], "高度": metrics["height"]},
            {"尺寸": _size_text(metrics["width"], metrics["height"])},
        )




class GifInputNode(StudioNode):
    """GIF 输入。

    处理：MediaManifest(MediaKind.ANIMATED_IMAGE, (path,)) 构造 + backend.extract_first_frame（首帧预览）
    参数：path（GifFileParam 文件选择行，默认空）
    组件：无增量（默认预览框）
    数值输出（ADR-0169 / ADR-0171）：宽度/高度/基准帧率（media_info.gif_source_metrics；
    基准帧率 = 1000 ÷ 最短正帧延迟，由最短帧延迟估算、受 GIF 10ms 量化与帧优化影响，
    无有效延迟为 None）
    """

    NODE_NAME = "GIF 输入"

    # 输入节点同族默认：清单产物 → 基础两项，文件探测项运行时追加（ADR-0142）。
    METADATA_SPEC = MANIFEST_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_input", self.NODE_NAME, NodeCategory.INPUT,
                keywords=('动画', '动图', '导入', '素材', 'animation'),
                icon=category_icon(NodeCategory.INPUT, "ri.file-gif-fill"),
                outputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("宽度", PortType.NUMBER, show_name=True),
                    PortDefinition("高度", PortType.NUMBER, show_name=True),
                    PortDefinition("基准帧率", PortType.NUMBER, show_name=True),
                ),
                params=(GifFileParam("path", "GIF 文件", default=""),),
            ),
            help=(
                "导入单个 GIF 文件\n"
                "输出格式化清单（预览为首帧）\n"
                "另输出数值端口：宽度/高度/基准帧率（基准帧率可接 GIF 合成的帧率输入端口；由最短帧延迟估算）"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输入节点产物为 MultiOutput（清单 + 数值端口）：解包清单摘要并合并数值。"""
        return _describe_manifest_output(output)

    @classmethod
    def execute(cls, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> MultiOutput:
        path = params.get("path", "")
        if not path:
            raise ValueError("请选择输入文件")
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(Path(path)),))
        # 默认截取第一帧作为后续节点（格式化解码前）的预览图。
        manifest = replace(manifest, preview=backend.extract_first_frame(manifest))
        metrics = gif_source_metrics(path)
        return _manifest_output(
            manifest,
            {"宽度": metrics["width"], "高度": metrics["height"], "基准帧率": metrics["fps"]},
            {"基准帧率": _fps_text(metrics["fps"])},
        )




class IcoInputNode(StudioNode):
    """ICO 输入。

    处理：backend.decode_ico 解码容器内全部分辨率为 PNG（从大到小）→
          MediaManifest(STATIC_SEQUENCE) 构造 + extract_first_frame（预览=最大分辨率）
    参数：path（IcoFileParam 文件选择行，默认空）
    组件：无增量（默认预览框）
    """

    NODE_NAME = "ICO 输入"

    # 输入节点同族默认：清单产物 → 基础两项，文件探测项运行时追加（ADR-0142）。
    METADATA_SPEC = MANIFEST_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ico_input", self.NODE_NAME, NodeCategory.INPUT,
                keywords=('图标', 'icon', '导入'),
                icon=category_icon(NodeCategory.INPUT, "mdi6.microsoft-windows"),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(IcoFileParam("path", "ICO 文件", default=""),),
            ),
            help=(
                "选择单个 ICO 图标文件\n"
                "解码为从大到小的 PNG 列表\n"
                "输出格式化清单（预览为最大分辨率）"
            ),
        )

    @classmethod
    def execute(cls, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> MediaManifest:
        path = params.get("path", "")
        if not path:
            raise ValueError("请选择输入文件")
        sources = backend.decode_ico(str(Path(path)))
        manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, sources)
        # 静态序列预览直接引用源文件（首张 = 最大分辨率，无需额外物化）。
        return replace(manifest, preview=backend.extract_first_frame(manifest))



class BlankSequenceNode(StudioNode):
    """空白序列：无输入 → 输出不透明纯白序列（用户定义分辨率与帧数）。

    处理：backend.blank_sequence(width, height, frames, color)
    参数：img_width/img_height/frames（IntParam spin 数值框）、key_color（ColorParam 色块按钮）
    输入端口：宽度 / 高度（PortType.NUMBER，param=img_width / img_height：连线值覆盖
          面板「宽度」/「高度」参数，断线恢复面板值）
    组件：帧滑条（PanelSpec.scrub_frames）

    供「序列相加」「分辨率统一」等多输入节点作对齐基准/背景；配合
    「分辨率统一」的最近邻缩放可实现像素画风倍数放大（见 ADR-0069）。
    """

    NODE_NAME = "空白序列"

    # 无输入的序列生成器：产物为图片序列 → 序列三项基础字段（ADR-0142）。
    METADATA_SPEC = SEQUENCE_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "blank_sequence", self.NODE_NAME, NodeCategory.INPUT,
                keywords=('画布', '占位', 'blank', '白板', '空序列'),
                icon=category_icon(NodeCategory.INPUT, "mdi6.checkbox-multiple-blank"),
                inputs=(
                    PortDefinition("宽度", PortType.NUMBER, show_name=True, param="img_width"),
                    PortDefinition("高度", PortType.NUMBER, show_name=True, param="img_height"),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 注意：参数名不能叫 width/height——NodeGraphQt 模型保留
                    # 这两个属性名（model.py 默认属性表），会抛 NodePropertyError。
                    IntParam("img_width", "宽度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("img_height", "高度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("frames", "帧数", default=1, minimum=1, maximum=100000, widget="spin"),
                    ColorParam("key_color", "背景色", default="#ffffff"),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "无输入（「宽度」「高度」可接数值端口覆盖面板值）\n"
                "生成纯白不透明图片序列，可定义宽高、帧数与背景色\n"
                "常作为「序列相加」「分辨率统一」等多输入节点的对齐基准/背景\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.blank_sequence(
            width=int(params["img_width"]),
            height=int(params["img_height"]),
            frames=int(params["frames"]),
            color=params["key_color"],
        )



class GradientSequenceNode(StudioNode):
    """渐变序列：无输入 → 输出线性渐变 RGB 序列（用户定义分辨率、两端颜色、角度与帧数）。

    处理：backend.gradient_sequence(width, height, frames, start_color, end_color, angle)
    参数：img_width/img_height/frames（IntParam spin 数值框）、
          start_color/end_color（ColorParam 色块按钮）、angle（FloatParam 滑条+数值框）
    输入端口：宽度 / 高度（PortType.NUMBER，param=img_width / img_height：连线值覆盖
          面板「宽度」/「高度」参数，断线恢复面板值）
    组件：帧滑条（PanelSpec.scrub_frames）

    与「空白序列」同属生成型输入节点，可作「序列相加」「分辨率统一」等多输入
    节点的对齐基准/背景，也可直接作为渐变蒙版素材。
    """

    NODE_NAME = "渐变色序列"

    # 无输入的序列生成器：产物为图片序列 → 序列三项基础字段（ADR-0142）。
    METADATA_SPEC = SEQUENCE_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gradient_sequence", self.NODE_NAME, NodeCategory.INPUT,
                keywords=("gradient", "背景", "色带", "渐层"),
                icon=category_icon(NodeCategory.INPUT, "mdi.gradient"),
                inputs=(
                    PortDefinition("宽度", PortType.NUMBER, show_name=True, param="img_width"),
                    PortDefinition("高度", PortType.NUMBER, show_name=True, param="img_height"),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 同「空白序列」：参数名不能叫 width/height（NodeGraphQt 模型保留）。
                    IntParam("img_width", "宽度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("img_height", "高度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("frames", "帧数", default=1, minimum=1, maximum=100000, widget="spin"),
                    ColorParam("start_color", "起点颜色", default="#000000"),
                    ColorParam("end_color", "终点颜色", default="#ffffff"),
                    FloatParam("angle", "渐变角度 °", default=0, minimum=-180, maximum=180, widget="slider"),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "无输入（「宽度」「高度」可接数值端口覆盖面板值）\n"
                "生成线性渐变图片序列，可定义宽高、帧数与渐变：\n"
                "起点颜色/终点颜色：渐变两端颜色（色块选取）\n"
                "渐变角度：渐变方向\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.gradient_sequence(
            width=int(params["img_width"]),
            height=int(params["img_height"]),
            frames=int(params["frames"]),
            start_color=params["start_color"],
            end_color=params["end_color"],
            angle=float(params["angle"]),
        )
