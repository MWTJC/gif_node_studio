from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

from ..media.backend import (
    MediaBackend,
    POSTERIZE_LEVELS,
    ordered_dither_map_names,
)
from ..core.domain import (
    AnalysisResult,
    CropSpec,
    MediaKind,
    MediaManifest,
    MultiOutput,
    SequenceArtifact,
    compose_trim,
)
from ..media.media_info import format_bytes, source_frame_count, video_duration_seconds
from .node_base import (
    BoolParam,
    ChoiceParam,
    ColorParam,
    FloatParam,
    GifFileParam,
    ImageFileParam,
    IntParam,
    NodeCategory,
    NodeDefinition,
    PaletteFileParam,
    ParameterPanel,
    PortDefinition,
    PortType,
    StudioNode,
    VideoFileParam,
)
from ..core.options import (
    COLOR_REDUCE_ALGORITHM,
    CROP_ASPECT,
    DITHER,
    GIFSICLE_COLORMAP,
    GIFSICLE_COLOR_METHOD,
    GIFSICLE_DITHER,
    GIFSICLE_OPTIMIZE,
    LENGTH_ALIGN_METHOD,
    QUANTIZE_COLORSPACE,
    QUANTIZE_DITHER,
    RESAMPLE,
    SCALE_STRATEGY,
)
from ..media.sequence import discover_numbered_sequence


class InputNode(StudioNode):
    """输入族基类：只拥有共享的输入执行算法与默认源解析行为。"""

    MEDIA_KIND: MediaKind

    @classmethod
    def execute(cls, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> MediaManifest:
        path = params.get("path", "")
        if not path:
            raise ValueError("请选择输入文件")
        sources = cls.resolve_sources(path)
        manifest = MediaManifest(cls.MEDIA_KIND, sources)
        # 默认截取第一帧作为后续节点（格式化解码前）的预览图。
        return replace(manifest, preview=backend.extract_first_frame(manifest))

    @classmethod
    def resolve_sources(cls, path: str) -> tuple[str, ...]:
        return (str(Path(path)),)


class VideoInputNode(InputNode):
    NODE_NAME = "视频输入"
    MEDIA_KIND = MediaKind.VIDEO

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "video_input", self.NODE_NAME, NodeCategory.INPUT,
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(VideoFileParam("path", "视频文件", default=""),),
            ),
            help="选择单个视频文件，\n输出格式化清单。",
        )


class ImageSequenceInputNode(InputNode):
    NODE_NAME = "静态图片序列输入"
    MEDIA_KIND = MediaKind.STATIC_SEQUENCE

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "image_sequence_input", self.NODE_NAME, NodeCategory.INPUT,
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(ImageFileParam("path", "序列首图", default=""),),
            ),
            help="选择诸如“abc_0001.png”图片序列的首张并自动识别，\n也可选择单张图片作为单帧序列输入；\n输出格式化清单。",
        )

    @classmethod
    def resolve_sources(cls, path: str) -> tuple[str, ...]:
        try:
            return tuple(str(item) for item in discover_numbered_sequence(path))
        except ValueError:
            # 允许单张非序列图片输入：文件名不以数字序号结尾时，
            # 把所选图片本身作为单帧序列（单帧同样走格式化/下游节点）。
            return (str(Path(path)),)


class GifInputNode(InputNode):
    NODE_NAME = "gif输入"
    MEDIA_KIND = MediaKind.ANIMATED_IMAGE

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_input", self.NODE_NAME, NodeCategory.INPUT,
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(GifFileParam("path", "GIF 文件", default=""),),
            ),
            help="导入单个 GIF 文件，\n输出格式化清单",
        )


class BlankSequenceNode(StudioNode):
    """空白序列：无输入 → 输出不透明纯白序列（用户定义分辨率与帧数）。

    供「序列相加」「分辨率统一」等多输入节点作对齐基准/背景；配合
    「分辨率统一」的最近邻缩放可实现像素画风倍数放大（见 ADR-0069）。
    """

    NODE_NAME = "空白序列"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "blank_sequence", self.NODE_NAME, NodeCategory.INPUT,
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 注意：参数名不能叫 width/height——NodeGraphQt 模型保留
                    # 这两个属性名（model.py 默认属性表），会抛 NodePropertyError。
                    IntParam("img_width", "宽度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("img_height", "高度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("frames", "帧数", default=1, minimum=1, maximum=100000, widget="spin"),
                    ColorParam("key_color", "背景色", default="#ffffff"),
                ),
            ),
            help=(
                "无输入\n"
                "生成纯白不透明图片序列，可定义分辨率（宽×高）与帧数（均为整数）；\n"
                "供「序列相加」「分辨率统一」等多输入节点作对齐基准/背景。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与格式化节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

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

    与「空白序列」同属生成型输入节点，可作「序列相加」「分辨率统一」等多输入
    节点的对齐基准/背景，也可直接作为渐变蒙版素材。
    """

    NODE_NAME = "渐变序列"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gradient_sequence", self.NODE_NAME, NodeCategory.INPUT,
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 同「空白序列」：参数名不能叫 width/height（NodeGraphQt 模型保留）。
                    IntParam("img_width", "宽度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("img_height", "高度", default=256, minimum=1, maximum=10000, widget="spin"),
                    IntParam("frames", "帧数", default=1, minimum=1, maximum=100000, widget="spin"),
                    ColorParam("start_color", "起点颜色", default="#000000"),
                    ColorParam("end_color", "终点颜色", default="#ffffff"),
                    FloatParam("angle", "渐变角度", default=0, minimum=-180, maximum=180, widget="slider"),
                ),
            ),
            help=(
                "无输入\n"
                "生成线性渐变图片序列\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与「空白序列」一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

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

class ManifestNode(StudioNode):
    """清单族基类：只拥有共享的输入校验。"""

    @classmethod
    def manifest(cls, inputs: list[Any]) -> MediaManifest:
        return cls.require_input(inputs)


class TimeTrimNode(ManifestNode):
    NODE_NAME = "时间截取"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "time_trim", self.NODE_NAME, NodeCategory.PREFORMAT,
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    FloatParam("start", "开始 %", default=0.0, minimum=0, maximum=100),
                    FloatParam("duration", "持续秒数", default=5.0, minimum=0.1, maximum=3600, widget="spin"),
                ),
            ),
            help="输入格式化清单（仅视频）\n滑条定义起点百分比，数值框指定持续秒数；\n输出格式化清单。",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.manifest(inputs)
        if manifest.kind is not MediaKind.VIDEO:
            raise ValueError("时间截取仅支持视频输入，当前输入为不支持的类型")
        duration = video_duration_seconds(manifest.sources[0])
        if not duration:
            raise ValueError("无法获取视频总时长，无法按百分比截取")
        total_frames = source_frame_count(manifest)
        fps = (total_frames / duration) if total_frames else None
        # 串行合成：start% 相对上游窗口（未截取时相对源全长），duration 为持续秒数；
        # 与 CropSpec.compose 同语义——后者基于前者的结果进一步截取，而非取交集。
        mode, start, end = compose_trim(
            upstream_mode=manifest.range_mode,
            upstream_start=manifest.start,
            upstream_end=manifest.end,
            own_mode="time",
            own_start_pct=float(params["start"]),
            own_duration=float(params["duration"]),
            total_seconds=duration,
            total_frames=total_frames,
            fps=fps,
        )
        trimmed = replace(manifest, range_mode=mode, start=start, end=end)
        # 运行后（未接格式化时）在预览框显示截取起点帧。
        preview = backend.extract_start_frame(trimmed) if backend is not None else None
        if preview is not None:
            trimmed = replace(trimmed, preview=preview)
        return trimmed


class FrameTrimNode(ManifestNode):
    NODE_NAME = "帧位截取"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "frame_trim", self.NODE_NAME, NodeCategory.PREFORMAT,
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    FloatParam("start", "开始 %", default=0.0, minimum=0, maximum=100),
                    IntParam("duration", "持续帧数", default=30, minimum=1, maximum=100000, widget="spin"),
                ),
            ),
            help="输入格式化清单\n滑条定义起点百分比，数值框指定持续帧数（整数；）\n输出格式化清单。",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.manifest(inputs)
        total = source_frame_count(manifest)
        if not total:
            raise ValueError("无法确定源总帧数，无法按百分比截取")
        fps = None
        duration = None
        if manifest.kind is MediaKind.VIDEO:
            duration = video_duration_seconds(manifest.sources[0])
            fps = (total / duration) if duration else None
        # 串行合成：start% 相对上游窗口（未截取时相对源全长），duration 为持续帧数；
        # 上游为时间窗口（视频）时按 fps 换算为帧窗口，进一步截取。
        mode, start, end = compose_trim(
            upstream_mode=manifest.range_mode,
            upstream_start=manifest.start,
            upstream_end=manifest.end,
            own_mode="frame",
            own_start_pct=float(params["start"]),
            own_duration=int(params["duration"]),
            total_seconds=duration,
            total_frames=total,
            fps=fps,
        )
        trimmed = replace(manifest, range_mode=mode, start=start, end=end)
        # 运行后（未接格式化时）在预览框显示截取起点帧。
        preview = backend.extract_start_frame(trimmed) if backend is not None else None
        if preview is not None:
            trimmed = replace(trimmed, preview=preview)
        return trimmed


class CropNode(ManifestNode):
    NODE_NAME = "画面裁剪"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "crop", self.NODE_NAME, NodeCategory.PREFORMAT,
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    ChoiceParam("aspect", "纵横比", options=CROP_ASPECT),
                    FloatParam("left", "左 %", default=0.0, minimum=0, maximum=99),
                    FloatParam("top", "上 %", default=0.0, minimum=0, maximum=99),
                    FloatParam("right", "右 %", default=100.0, minimum=1, maximum=100),
                    FloatParam("bottom", "下 %", default=100.0, minimum=1, maximum=100),
                ),
            ),
            help=(
                "输入格式化清单\n"
                "鼠标拖动裁剪视频画面\n"
                "纵横比下拉选择锁定裁剪框比例（自由/1:1/4:3/3:2/16:9/21:9/9:16），"
                "锁定时拖动四条边与四角始终维持该比例\n"
                "输出格式化清单。"
            ),
        )

    def create_panel(self):
        # 可视化裁剪面板：源图 + 红色裁剪线拖拽，替代左/上/右/下四个滑条。
        return ParameterPanel(self.definition, crop_overlay=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.manifest(inputs)
        own = CropSpec(*(float(params[name]) / 100 for name in ("left", "top", "right", "bottom")))
        # 与上游裁剪合成：预览按数据级链式累积，解码规格也必须累积，
        # 否则链式裁剪时格式化解码只会应用最后一个裁剪节点。
        effective = manifest.crop.compose(own)
        # 默认处理前节点（如输入节点）给出的预览帧作为处理示意，
        # 输出的清单携带处理后的预览图。
        preview = backend.crop_preview(manifest, own)
        return replace(manifest, crop=effective, preview=preview)


class FormatNode(ManifestNode):
    """Name intentionally kept stable because NodeGraphQt serializes it."""

    NODE_NAME = "格式化"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "format", self.NODE_NAME, NodeCategory.FORMAT,
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(IntParam("scale_percent", "解码分辨率 %", default=100, minimum=1, maximum=100),),
            ),
            help=(
                "输入格式化清单\n解码节点，将清单格式化为图片序列；\n输出图片序列。"
            ),
        )

    def create_panel(self):
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = replace(
            cls.manifest(inputs),
            scale_percent=int(params["scale_percent"]),
        )
        return backend.format_manifest(manifest)


class SequenceNode(StudioNode):
    """序列族基类：只拥有共享的输入校验。"""

    @classmethod
    def sequence(cls, inputs: list[Any]) -> SequenceArtifact:
        return cls.require_input(inputs)


class ColorAdjustmentNode(SequenceNode):
    CHANNEL: str

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.adjust_color(cls.sequence(inputs), **{cls.CHANNEL: float(params["amount"])})


class BrightnessNode(ColorAdjustmentNode):
    NODE_NAME = "亮度调整"
    CHANNEL = "brightness"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "brightness", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(FloatParam("amount", "亮度", default=0.0, minimum=-100, maximum=100),),
            ),
            help="输入图片序列\n调整亮度。\n输出图片序列",
        )


class SaturationNode(ColorAdjustmentNode):
    NODE_NAME = "饱和度调整"
    CHANNEL = "saturation"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "saturation", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(FloatParam("amount", "饱和度", default=0.0, minimum=-100, maximum=200),),
            ),
            help="输入图片序列\n调整饱和度。\n输出图片序列",
        )


class HueNode(ColorAdjustmentNode):
    NODE_NAME = "色相调整"
    CHANNEL = "hue"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "hue", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(FloatParam("amount", "色相", default=0.0, minimum=-180, maximum=180),),
            ),
            help="输入图片序列\n旋转色相。\n输出图片序列",
        )


class ColorBalanceNode(SequenceNode):
    NODE_NAME = "色彩平衡调整"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "color_balance", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    FloatParam("red", "红", default=0.0, minimum=-100, maximum=100),
                    FloatParam("green", "绿", default=0.0, minimum=-100, maximum=100),
                    FloatParam("blue", "蓝", default=0.0, minimum=-100, maximum=100),
                ),
            ),
            help="输入图片序列\n分别缩放红、绿、蓝通道，不处理 Alpha。\n输出图片序列",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        output = backend._job_dir("balance")
        paths = []
        factors = tuple(max(0, 1 + float(params[name]) / 100) for name in ("red", "green", "blue"))
        for index, source in enumerate(artifact.frames):
            image = Image.open(source).convert("RGBA")
            red, green, blue, alpha = image.split()
            channels = [
                channel.point(lambda value, factor=factor: min(255, round(value * factor)))
                for channel, factor in zip((red, green, blue), factors)
            ]
            target = output / f"frame_{index:06d}.png"
            Image.merge("RGBA", (*channels, alpha)).save(target)
            paths.append(str(target))
        return SequenceArtifact(tuple(paths), artifact.width, artifact.height, True, str(output))


class BinarizeNode(SequenceNode):
    NODE_NAME = "二值化"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "binarize", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(IntParam("threshold", "阈值", default=128, minimum=0, maximum=255),),
            ),
            help=(
                "输入图片序列\n"
                "转灰度后按阈值二值化。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.binarize_sequence(cls.sequence(inputs), threshold=int(params["threshold"]))


class GrayscaleNode(SequenceNode):
    NODE_NAME = "灰度化"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "grayscale", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
            ),
            help="输入图片序列\n转灰度（R==G==B），Alpha 保留。\n输出图片序列",
        )

    def create_panel(self):
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.grayscale_sequence(cls.sequence(inputs))


class ContrastNode(SequenceNode):
    NODE_NAME = "对比度调整"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "contrast", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(FloatParam("amount", "对比度", default=0.0, minimum=-100, maximum=100),),
            ),
            help="输入图片序列\n调整对比度（正值增强、负值减弱），Alpha 保留。\n输出图片序列",
        )

    def create_panel(self):
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.contrast_sequence(cls.sequence(inputs), amount=float(params["amount"]))


class InvertNode(SequenceNode):
    NODE_NAME = "反相"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "invert", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
            ),
            help=(
                "输入图片序列\n"
                "把每帧颜色反相，Alpha 保留。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与其它一般处理节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.invert_sequence(cls.sequence(inputs))


class SuperKeyNode(SequenceNode):
    """超级键：按用户选取的背景色抠像（PR 颜色键/超级键式），边缘处理强弱可调。"""

    NODE_NAME = "超级键"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "super_key", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 背景色由 QColorDialog 选取（ColorParam 色块按钮控件）；
                    # 默认绿幕色（与设置「透明背景色」默认一致）。
                    ColorParam("key_color", "背景色", default="#00ff00"),
                    FloatParam("edge_strength", "边缘处理强弱 %", default=50.0, minimum=0, maximum=100),
                ),
            ),
            help=(
                "输入图片序列\n"
                "按选定的背景色抠像（颜色键/超级键）：颜色接近背景色的像素变为透明；\n"
                "背景色：点击色块从 QColorDialog 选取；\n"
                "边缘处理强弱：0% 硬边二值抠像，100% 大范围柔和过渡（羽化边缘）。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与其它一般处理节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        # '#rrggbb' → (r, g, b) 三元组（hex 字符串为预设持久化格式）。
        hex_color = str(params["key_color"])
        key_color = tuple(int(hex_color[index:index + 2], 16) for index in (1, 3, 5))
        return backend.color_key_sequence(
            cls.sequence(inputs),
            key_color=key_color,
            edge_strength=float(params["edge_strength"]),
        )


class RotateNode(SequenceNode):
    """旋转：输入序列 → 输出序列，按角度旋转每帧，空隙用全透明像素填充。

    边界策略：
    - 不勾选「内接最大矩形裁剪」（默认）：按最小外接矩形确定画布，
      旋转造成的三角空隙为全透明像素；
    - 勾选：把旋转结果居中裁剪为旋转后内容的最大轴对齐内接矩形，
      画布更小、内容完整无空隙。
    """

    NODE_NAME = "旋转"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "rotate", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    FloatParam("angle", "角度", default=0.0, minimum=-180.0, maximum=180.0),
                    BoolParam("inscribe", "内接最大矩形裁剪", default=False),
                ),
            ),
            help=(
                "输入图片序列\n"
                "按角度旋转每帧（正角度逆时针），空隙用全透明像素填充。\n"
                "不勾选「内接最大矩形裁剪」（默认）：按最小外接矩形确定画布边界，四角为透明空隙。\n"
                "勾选「内接最大矩形裁剪」：裁剪为旋转后内容的最大轴对齐内接矩形（画布更小、无空隙）。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与其它一般处理节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @staticmethod
    def _rotated_size(width: int, height: int, angle: float) -> tuple[int, int]:
        """最小外接矩形画布尺寸——与 PIL ``rotate(expand=True)`` 完全一致。

        PIL 用「绕中心旋转后四角坐标的 ceil(max)−floor(min)」计算画布，
        比纯几何外接矩形（W|c|+H|s| 四舍五入）在亚像素上可能大 1px；
        必须复刻同一算法，输出画布尺寸才与实际帧一致。
        """
        w, h = float(width), float(height)
        a = -math.radians(angle % 360.0)
        ca = round(math.cos(a), 15)
        sa = round(math.sin(a), 15)
        cx, cy = w / 2.0, h / 2.0
        # 绕中心旋转的平移项（与 PIL matrix[2]/[5] 相同）
        tx = ca * -cx + sa * -cy + cx
        ty = -sa * -cx + ca * -cy + cy
        xx, yy = [], []
        for x, y in ((0.0, 0.0), (w, 0.0), (w, h), (0.0, h)):
            xx.append(ca * x + sa * y + tx)
            yy.append(-sa * x + ca * y + ty)
        return math.ceil(max(xx)) - math.floor(min(xx)), math.ceil(max(yy)) - math.floor(min(yy))

    @staticmethod
    def _inscribed_size(width: int, height: int, angle: float) -> tuple[int, int]:
        """最大轴对齐内接矩形尺寸（向下取整，保证内容完整不被裁到）。"""
        theta = math.radians(angle)
        c, s = abs(math.cos(theta)), abs(math.sin(theta))
        if s < 1e-9:  # 0°/±180°：无旋转效果
            return width, height
        if c < 1e-9:  # ±90°/±270°：旋转后无空隙
            return height, width
        denom = c * c - s * s
        if abs(denom) > 1e-9:
            w = (width * c - height * s) / denom
            h = (height * c - width * s) / denom
            if w > 0 and h > 0:
                return max(1, math.floor(w)), max(1, math.floor(h))
        candidates: list[tuple[float, float]] = []
        # 约束 w·s + h·c ≤ H 单独收紧（旋转后细边主导）
        w, h = height / (2 * s), height / (2 * c)
        if w * c + h * s <= width + 1e-9:
            candidates.append((w, h))
        # 约束 w·c + h·s ≤ W 单独收紧
        w, h = width / (2 * c), width / (2 * s)
        if w * s + h * c <= height + 1e-9:
            candidates.append((w, h))
        if candidates:
            w, h = max(candidates, key=lambda pair: pair[0] * pair[1])
            return max(1, math.floor(w)), max(1, math.floor(h))
        # 兜底（理论不可达）：退回外接矩形
        return RotateNode._rotated_size(width, height, angle)

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        angle = float(params["angle"])
        inscribe = bool(params.get("inscribe", False))
        if inscribe:
            canvas_w, canvas_h = cls._inscribed_size(artifact.width, artifact.height, angle)
        else:
            canvas_w = canvas_h = None
        output = backend._job_dir("rotate")
        paths = []
        for index, source in enumerate(artifact.frames):
            image = Image.open(source).convert("RGBA")
            rotated = image.rotate(
                angle,
                resample=Image.Resampling.BICUBIC,
                expand=True,
                fillcolor=(0, 0, 0, 0),
            )
            if not inscribe and canvas_w is None:
                # 外接模式画布以实际旋转帧为准（与 PIL expand=True 一致，
                # 避免亚像素取整差异导致 SequenceArtifact 尺寸与帧不符）。
                canvas_w, canvas_h = rotated.size
            if inscribe:
                left = max(0, (rotated.width - canvas_w) // 2)
                top = max(0, (rotated.height - canvas_h) // 2)
                rotated = rotated.crop((left, top, left + canvas_w, top + canvas_h))
            target = output / f"frame_{index:06d}.png"
            rotated.save(target)
            paths.append(str(target))
        return SequenceArtifact(tuple(paths), canvas_w, canvas_h, True, str(output))

class AspectRatioNode(SequenceNode):
    """纵横比挤压：输入序列 → 输出序列，按因子非等比缩放帧宽控制纵横比。"""

    NODE_NAME = "纵横比挤压"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "aspect_squeeze", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(FloatParam("factor", "挤压程度", default=1.0, minimum=0.2, maximum=5.0),),
            ),
            help=(
                "输入图片序列\n"
                "按因子非等比缩放帧宽（高度不变）控制纵横比：\n"
                "1.0 = 不变；小于 1 横向压扁（更窄），大于 1 横向拉宽（更扁）。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与其它一般处理节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.squeeze_aspect_sequence(
            cls.sequence(inputs), factor=float(params["factor"])
        )


class PingPongNode(SequenceNode):
    NODE_NAME = "序列倒带"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ping_pong", self.NODE_NAME, NodeCategory.SEQUENCE,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
            ),
            help=(
                "输入图片序列\n"
                "把序列倒序输出（倒带）\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与格式化节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.rewind_sequence(cls.sequence(inputs))


class SequenceAddNode(SequenceNode):
    """序列相加：输入序列A/序列B，以 A 分辨率为基准缩放 B 后追加到 A 末尾。"""

    NODE_NAME = "序列相加"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sequence_add", self.NODE_NAME, NodeCategory.SEQUENCE,
                inputs=(
                    PortDefinition("序列A", PortType.SEQUENCE, show_name=True),
                    PortDefinition("序列B", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.RESAMPLE / options.SCALE_STRATEGY
                    # （标签/默认值/机器键派生，修改选项只改 options.py 一处）。
                    ChoiceParam("resample", "缩放算法", options=RESAMPLE),
                    ChoiceParam("strategy", "缩放策略", options=SCALE_STRATEGY),
                ),
            ),
            help=(
                "输入图片序列A、序列B\n"
                "以 A 序列分辨率为基准，把 B 序列按所选缩放算法与缩放策略缩放后追加到 A 末尾。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        if len(inputs) < 2 or inputs[0] is None or inputs[1] is None:
            raise ValueError("序列相加需要连接两个输入序列（序列A、序列B）")
        a, b = inputs[0], inputs[1]
        if not isinstance(a, SequenceArtifact) or not isinstance(b, SequenceArtifact):
            raise ValueError("序列相加的两个输入都必须是图片序列")
        return backend.concat_sequences(
            a,
            b,
            # 标签 → 机器键（后端按机器键分支/查值，稳定不随显示名漂移）。
            resample=RESAMPLE.key_of(params["resample"]),
            strategy=SCALE_STRATEGY.key_of(params["strategy"]),
        )


class SequenceTrimNode(SequenceNode):
    """序列截取：输入序列 → 输出序列，按用户输入的 int 起始帧/结束帧截取 [start, end)。"""

    NODE_NAME = "序列截取"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sequence_trim", self.NODE_NAME, NodeCategory.SEQUENCE,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    IntParam("start", "起始帧", default=0, minimum=0, maximum=1000000, widget="spin"),
                    IntParam("end", "结束帧", default=0, minimum=0, maximum=1000000, widget="spin"),
                ),
            ),
            help=(
                "输入图片序列\n"
                "截取 [起始帧, 结束帧) 区间（结束帧不包含）；\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与格式化/抽帧节点一致：可拖动滑条逐帧预览截取结果。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        return backend.trim_sequence(
            artifact,
            start=int(params["start"]),
            end=int(params["end"]),
        )


class ResolutionAlignNode(SequenceNode):
    """分辨率统一：输入序列A/序列B，以 A 分辨率为基准把 B 缩放到 A 尺寸（供通道合并前对齐）。"""

    NODE_NAME = "分辨率统一"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "resolution_align", self.NODE_NAME, NodeCategory.SEQUENCE,
                inputs=(
                    PortDefinition("序列A", PortType.SEQUENCE, show_name=True),
                    PortDefinition("序列B", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 与「序列相加」完全一致的缩放选项（单一源头 options.py）。
                    ChoiceParam("resample", "缩放算法", options=RESAMPLE),
                    ChoiceParam("strategy", "缩放策略", options=SCALE_STRATEGY),
                ),
            ),
            help=(
                "输入图片序列A、序列B\n"
                "以 A 序列分辨率为基准，把 B 序列按所选缩放算法与缩放策略缩放\n"
                "输出处理后的 B 序列（帧数不变，尺寸 = A 的尺寸）。"
            ),
        )

    def create_panel(self):
        # 与「序列相加」一致：可拖动滑条逐帧预览处理后的 B 序列。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        if len(inputs) < 2 or inputs[0] is None or inputs[1] is None:
            raise ValueError("分辨率统一需要连接两个输入序列（序列A、序列B）")
        a, b = inputs[0], inputs[1]
        if not isinstance(a, SequenceArtifact) or not isinstance(b, SequenceArtifact):
            raise ValueError("分辨率统一的两个输入都必须是图片序列")
        return backend.align_resolution(
            a,
            b,
            # 标签 → 机器键（与「序列相加」一致）。
            resample=RESAMPLE.key_of(params["resample"]),
            strategy=SCALE_STRATEGY.key_of(params["strategy"]),
        )


class LengthAlignNode(SequenceNode):
    """序列长度统一：输入序列A/序列B，按 A 的长度统一 B 的帧数（延长方式可选）。"""

    NODE_NAME = "序列长度统一"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "length_align", self.NODE_NAME, NodeCategory.SEQUENCE,
                inputs=(
                    PortDefinition("序列A", PortType.SEQUENCE, show_name=True),
                    PortDefinition("序列B", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(ChoiceParam("method", "方式", options=LENGTH_ALIGN_METHOD),),
            ),
            help=(
                "输入图片序列A、序列B\n"
                "按 A 序列的长度统一 B：B 短于 A 时按所选方式延长到 A 的长度\n"
                "方式一 循环复制：按原序列周期重复（如 B=[f0,f1,f2]、A 长 5 → [f0,f1,f2,f0,f1]）；\n"
                "方式二 均匀采样：重复帧尽量均匀分布（整数倍时每帧均等复制，如 B=[f0,f1,f2,f3]、"
                "A 长 8 → [f0,f0,f1,f1,f2,f2,f3,f3]；非整数倍时均匀插入，如 A 长 6 → [f0,f1,f1,f2,f3,f3]）；\n"
                "B 长于 A 时两种方式均保留前 len(A) 帧。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与「序列截取」一致：可拖动滑条逐帧预览截取后的 B 序列。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        if len(inputs) < 2 or inputs[0] is None or inputs[1] is None:
            raise ValueError("序列长度统一需要连接两个输入序列（序列A、序列B）")
        a, b = inputs[0], inputs[1]
        if not isinstance(a, SequenceArtifact) or not isinstance(b, SequenceArtifact):
            raise ValueError("序列长度统一的两个输入都必须是图片序列")
        return backend.align_length(
            a,
            b,
            method=LENGTH_ALIGN_METHOD.key_of(params["method"]),
        )


class IconComposeNode(SequenceNode):
    """ico合成：把若干单帧序列合成为多尺寸图标序列（ICO 分级）。

    - 至少一个输入序列；每个输入序列必须为单帧（长度 ≠ 1 报错）；
    - 「自动分级」勾选（默认）：取分辨率最高的输入，按常见 icon 分辨率
      阶梯逐级缩小（16/24/32/48/64/128/256/512/1024，最小 16×16）；
    - 不勾选：按端口顺序原样输出各输入的单帧（手动提供各尺寸）。
    """

    NODE_NAME = "ico合成"

    # 输出类节点框架契约（ui.py 按类属性派生导出按钮分派与固定缓存保留）：
    EXPORT_KIND = "ico"                 # 导出类型（ui.export_node 按此分派）
    CACHE_FILENAME = "preview.ico"      # 运行写入本节点工作区的固定缓存 .ico 文件

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ico_compose", self.NODE_NAME, NodeCategory.OUTPUT,
                inputs=tuple(
                    PortDefinition(f"序列{i}", PortType.SEQUENCE, show_name=True)
                    for i in range(1, 7)
                ),
                outputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("格式化清单", PortType.MANIFEST),
                ),
                params=(BoolParam("auto_grade", "自动分级", default=True),),
            ),
            help=(
                "输入若干图片序列（每个序列必须为单帧）\n"
                "合成为多尺寸图标序列；\n"
                "自动分级：取分辨率最高的输入，按常见 icon 分辨率逐级缩小\n"
                "（16/24/32/48/64/128/256/512/1024，最小 16×16，只缩小不放大）；\n"
                "不勾选：按端口顺序原样输出各输入的单帧（手动提供各尺寸）。\n"
                "运行写缓存 preview.ico，「导出…」弹框保存（默认 output.ico）；\n"
                "输出图片序列；\n"
                "另输出格式化清单（各分辨率帧），供 ico分辨率查看 等分析节点使用"
            ),
        )

    def create_panel(self):
        # 与其它序列处理节点一致：可拖动滑条逐帧预览各尺寸图标；含导出按钮。
        return ParameterPanel(self.definition, scrub_frames=True, export_enabled=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        # 多输入节点：未连接的端口在执行计划中占位为 None，后端自行过滤。
        artifact = backend.icon_compose(inputs, auto_grade=bool(params["auto_grade"]))
        # 固定缓存 .ico（导出按钮把该文件复制到用户选择的路径）。
        backend.write_ico(artifact, backend.workspace / cls.CACHE_FILENAME)
        # 清单输出端口：把各分辨率帧作为清单源（ico分辨率查看 按源逐张 1:1 拼贴）。
        manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, tuple(artifact.frames))
        return MultiOutput({"序列图片": artifact, "格式化清单": manifest})


class GifExportNode(SequenceNode):
    NODE_NAME = "GIF 合成"

    # 导出终端节点的框架契约（ui.py 按类属性派生导出按钮分派与固定缓存保留，
    # 不再平行维护 kind 字符串集合/缓存文件名常量）：
    EXPORT_KIND = "gif"                 # 导出类型（ui.export_node 按此分派）
    CACHE_FILENAME = "preview.gif"      # 运行写入本节点工作区的固定缓存文件

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_export", self.NODE_NAME, NodeCategory.OUTPUT,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("格式化清单", PortType.MANIFEST),
                ),
                params=(
                    FloatParam("fps", "帧速", default=12.0, minimum=0.1, maximum=100),
                    IntParam("size_percent", "尺寸 %", default=100, minimum=1, maximum=100),
                    # 纯显示选项（与「图片1:1分辨率查看」的「透明背景」一致）：
                    # 勾选后预览框改用绿幕/品红色，便于观察透明通道，不触发运行。
                    BoolParam("transparent_preview", "透明预览", default=False),
                ),
            ),
            help=(
                "输入图片序列\n"
                "合并图片序列为 gif 文件（按输入**原样合成**："
                "不做帧优化/透明优化，帧间未变化区域全幅存储；"
                "颜色数/仿色由上游「颜色量化」节点控制）；\n"
                "可导出到本地文件；\n"
                "另输出格式化清单（生成的 gif），供 gif优化分析 节点查看存储情况"
            ),
        )

    def create_panel(self):
        # preview_1to1：预览框与「图片1:1分辨率查看」节点一致——按 GIF 原始
        # 像素尺寸显示，不缩放、不裁剪（gif 合成产物 preview.gif 为最终画布尺寸）；
        # preview_bg_param：把「透明预览」勾选框接为纯显示选项（绿幕/品红背景）。
        return ParameterPanel(
            self.definition,
            export_enabled=True,
            preview_1to1=True,
            preview_bg_param="transparent_preview",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        # 无路径参数：始终写入本节点工作区的固定缓存文件 preview.gif，
        # 导出按钮把该文件复制到用户选择的路径。
        artifact = cls.sequence(inputs)
        path = backend.export_gif(
            artifact, backend.workspace / cls.CACHE_FILENAME,
            fps=float(params["fps"]),
            width_percent=int(params["size_percent"]),
        )
        # 清单输出端口：携带生成的 gif 文件路径（gif优化分析 按文件结构解码）。
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(path),))
        return MultiOutput({"序列图片": artifact, "格式化清单": manifest})


class GifOptimizeNode(StudioNode):
    """GIF 优化节点：gifsicle 后处理（GIF 文件级优化，见[关键 ADR-0078]）。

    输入为 GIF 文件清单（GIF 合成节点的「格式化清单」输出端口），输出
    更新后的清单指向优化后的 GIF——wand 管像素质量（合成），gifsicle 管
    文件体积（-O3 帧优化 / --lossy 有损压缩 / GIF 级再降色 / 固定色板），
    职责互补，不破坏 wand 组装的共享调色板。
    """

    NODE_NAME = "GIF 优化（gifsicle）"

    # 导出终端节点的框架契约：与 GIF 合成节点一致——固定缓存 preview.gif，
    # 导出按钮把优化后的 GIF 复制到用户路径（ui.py 按 EXPORT_KIND 分派）。
    EXPORT_KIND = "gif"
    CACHE_FILENAME = "preview.gif"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_optimize", self.NODE_NAME, NodeCategory.OUTPUT,
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    # 选项唯一源头：options.GIFSICLE_*（机器键 = gifsicle
                    # CLI 选项，后端经 key_of 分支）。
                    ChoiceParam("optimize", "优化级别", options=GIFSICLE_OPTIMIZE),
                    IntParam("lossy", "有损度(0=关)", default=0, minimum=0, maximum=200),
                    # GIF 级再降色总开关：勾选后颜色数/取色方法/仿色/固定色板
                    # 可用（gifsicle 的 --dither/--color-method/--use-colormap
                    # 仅配合 --colors 生效，未勾选时这些参数不参与命令行）。
                    BoolParam("recolor", "GIF 级降色", default=False),
                    IntParam("colors", "颜色数", default=128, minimum=2, maximum=256,
                             enabled_when=("recolor", (True,))),
                    ChoiceParam("color_method", "取色方法", options=GIFSICLE_COLOR_METHOD,
                                enabled_when=("recolor", (True,))),
                    ChoiceParam("dither", "仿色", options=GIFSICLE_DITHER,
                                enabled_when=("recolor", (True,))),
                    ChoiceParam("colormap", "固定色板", options=GIFSICLE_COLORMAP,
                                enabled_when=("recolor", (True,))),
                    PaletteFileParam("colormap_file", "色板文件",
                                     enabled_when=("colormap", ("自定义文件",))),
                    BoolParam("careful", "兼容模式(--careful)", default=False),
                ),
            ),
            help=(
                "输入格式化清单（GIF 合成节点生成的 GIF 文件）\n"
                "用 gifsicle 做 GIF 文件级优化（不改变像素合成，只压缩文件体积）：\n"
                "优化级别=-O1（只存变化区域）/-O2（另做透明优化）/-O3（多策略择优，默认）；\n"
                "有损度=--lossy 0–200（0=关闭；数值越大体积越小、伪影越明显）；\n"
                "GIF 级降色=--colors+--color-method 对 GIF 再降色（diversity 从现有颜色\n"
                "取严格子集，不产生中间色；blend-diversity 混合色；median-cut 中位切割），\n"
                "配合仿色（--dither：Floyd-Steinberg/Atkinson/ro64/o3/o4/o8/有序）与\n"
                "固定色板（--use-colormap：web 216 色/灰度/黑白/自定义文本色板或 GIF 色表）；\n"
                "兼容模式=--careful（极小化 GIF 兼容老 Java/IE 播放器）；\n"
                "不保证缩小（罕见变大）；--lossy/--colors 不可逆，重复优化累积伪影。\n"
                "输出格式化清单（优化后的 GIF），可导出到本地文件；\n"
                "优化效果可用 gif优化分析 节点目检（存储帧视图）"
            ),
        )

    def create_panel(self):
        # 与 GIF 合成节点一致：导出按钮 + 预览框按 GIF 原始像素 1:1 显示。
        return ParameterPanel(self.definition, export_enabled=True, preview_1to1=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.require_input(inputs)
        if not isinstance(manifest, MediaManifest):
            raise ValueError("GIF 优化：输入必须是格式化清单")
        # 无路径参数：始终写入本节点工作区的固定缓存文件 preview.gif，
        # 导出按钮把该文件复制到用户选择的路径。
        path = backend.workspace / cls.CACHE_FILENAME
        optimized, before, after = backend.optimize_gif(
            manifest,
            path,
            # 标签 → 机器键（后端按机器键分支，稳定不随显示名漂移）。
            optimize=GIFSICLE_OPTIMIZE.key_of(params["optimize"]),
            lossy=int(params["lossy"]),
            recolor=bool(params["recolor"]),
            colors=int(params["colors"]),
            color_method=GIFSICLE_COLOR_METHOD.key_of(params["color_method"]),
            dither=GIFSICLE_DITHER.key_of(params["dither"]),
            colormap=GIFSICLE_COLORMAP.key_of(params["colormap"]),
            colormap_file=params.get("colormap_file") or None,
            careful=bool(params["careful"]),
        )
        ratio = f"{after / before * 100:.1f}%" if before > 0 else "—"
        return MultiOutput(
            {"格式化清单": optimized},
            metadata={
                "优化前大小": format_bytes(before),
                "优化后大小": format_bytes(after),
                "压缩率": ratio,
            },
        )


class DitherNode(SequenceNode):
    """颜色深度节点：序列→序列（PS「存储为 Web 所用格式」式降低颜色深度 + 仿色）。"""

    NODE_NAME = "颜色深度（已过时）"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "dither", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.COLOR_REDUCE_ALGORITHM / options.DITHER；
                    # enabled_when 的允许取值同样由选项组派生（labels_of_keys），
                    # 互斥规则不再手写标签串（防止与选项组漂移）。
                    ChoiceParam("algorithm", "降低颜色深度算法", options=COLOR_REDUCE_ALGORITHM),
                    IntParam("colors", "颜色数", default=256, minimum=2, maximum=256,
                             enabled_when=("algorithm", COLOR_REDUCE_ALGORITHM.labels_of_keys("adaptive", "perceptual", "grayscale"))),
                    ChoiceParam("dither", "仿色算法", options=DITHER),
                    ChoiceParam("map", "图案阈值图", default="o8x8", choices=ordered_dither_map_names(),
                                enabled_when=("dither", DITHER.labels_of_keys("pattern"))),
                    ChoiceParam("levels", "均匀色阶", default="13", choices=POSTERIZE_LEVELS,
                                enabled_when=("dither", DITHER.labels_of_keys("pattern"))),
                ),
            ),
            help=(
                "⚠️ 已过时：本节点按 PS「存储为 Web 所用格式」语义设计，"
                "与 ImageMagick 原生特性差距较大（固定色板/取色方式为手写补丁），"
                "不建议新工作流使用；请改用「颜色量化」节点"
                "（IM 原生 -quantize/-colors/-treedepth/-dither/-ordered-dither/-posterize）。"
                "\n（以下为旧说明，仅存档参考）\n"
                "输入图片序列\n降低颜色深度并仿色（仿ps但效果欠佳）"
                "可感知=octree 量化（sRGB）；\n"
                "随样性=Lab 感知空间量化；\n"
                "受限(Web)=216 色 web-safe 固定色板；\n"
                "灰度/黑白=先转灰度再量化（黑白固定 2 色）；\n"
                "Windows/Mac OS=映射系统色板 PNG\n"
                "只作用于 RGB，保留 Alpha。\n"
                "输出图片序列。"
            ),
        )

    def create_panel(self):
        # 与格式化节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.color_reduce_sequence(
            cls.sequence(inputs),
            # 标签 → 机器键（后端按机器键分支，稳定不随显示名漂移）。
            algorithm=COLOR_REDUCE_ALGORITHM.key_of(params["algorithm"]),
            colors=int(params["colors"]),
            dither=DITHER.key_of(params["dither"]),
            map_name=params["map"],
            levels=params["levels"],
        )


class ColorQuantizeNode(SequenceNode):
    """颜色量化节点：IM 原生颜色减少（序列→序列）。

    参数直接映射 ImageMagick 操作符（见[关键 ADR-0076]）：``-quantize`` 量化
    色彩空间、``-colors`` 颜色数、``-treedepth`` 树深度、``-dither`` 量化仿色、
    ``-ordered-dither`` 有序仿色预处理、``-posterize`` 海报化。不做 PS「存储为
    Web 所用格式」语义对齐，不携带旧「颜色深度」节点的固定色板/取色补丁。
    """

    NODE_NAME = "颜色量化（IM）"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "color_quantize", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.QUANTIZE_COLORSPACE / QUANTIZE_DITHER。
                    ChoiceParam("colorspace", "量化色彩空间", options=QUANTIZE_COLORSPACE),
                    IntParam("colors", "颜色数", default=256, minimum=2, maximum=256),
                    IntParam("treedepth", "树深度", default=0, minimum=0, maximum=8),
                    # 量化仿色与有序仿色互斥：勾选「有序仿色」后置灰（IM CLI 中
                    # -ordered-dither 与 -dither 是两个独立操作，叠加会双重仿色）。
                    ChoiceParam("dither", "仿色", options=QUANTIZE_DITHER,
                                enabled_when=("use_ordered", (False,))),
                    BoolParam("use_ordered", "有序仿色", default=False),
                    ChoiceParam("ordered_map", "阈值图", default="o8x8",
                                choices=ordered_dither_map_names(),
                                enabled_when=("use_ordered", (True,))),
                    ChoiceParam("levels", "均匀色阶", default="13", choices=POSTERIZE_LEVELS,
                                enabled_when=("use_ordered", (True,))),
                    IntParam("posterize_levels", "海报化色阶(0=关)", default=0,
                             minimum=0, maximum=256, widget="spin"),
                ),
            ),
            help=(
                "输入图片序列\n"
                "按 ImageMagick 原生特性降低颜色数（共享调色板）：\n"
                "量化色彩空间=-quantize 分桶空间（sRGB 默认；灰度=先转灰度再量化；"
                "透明=把 Alpha 纳入量化）；\n"
                "颜色数=-colors（2–256，整条序列共享一个调色板）；\n"
                "树深度=-treedepth（0=自动）；\n"
                "仿色=-dither（扩散/无仿色/Riemersma）；\n"
                "有序仿色=-ordered-dither 预处理（阈值图+均匀色阶，勾选后仿色置灰）；\n"
                "海报化色阶=-posterize 每通道均匀色阶（0=关闭）。\n"
                "Alpha：透明空间纳入量化；其余空间保留原 Alpha 精确不变。\n"
                "输出图片序列。"
            ),
        )

    def create_panel(self):
        # 与格式化节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.color_quantize_sequence(
            cls.sequence(inputs),
            # 标签 → 机器键（后端按机器键分支，稳定不随显示名漂移）。
            colorspace=QUANTIZE_COLORSPACE.key_of(params["colorspace"]),
            colors=int(params["colors"]),
            treedepth=int(params["treedepth"]),
            dither=QUANTIZE_DITHER.key_of(params["dither"]),
            use_ordered=bool(params["use_ordered"]),
            ordered_map=params["ordered_map"],
            levels=params["levels"],
            posterize_levels=int(params["posterize_levels"]),
        )


class SamplingNode(SequenceNode):
    """抽帧：按「定义帧速/输出帧速」的比值对序列抽帧（帧率转换）。"""

    NODE_NAME = "抽帧"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sampling", self.NODE_NAME, NodeCategory.SEQUENCE,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    IntParam("input_fps", "定义帧速", default=30, minimum=1, maximum=100000, widget="spin"),
                    IntParam("output_fps", "输出帧速", default=12, minimum=1, maximum=100000, widget="spin"),
                ),
            ),
            help=(
                "输入图片序列\n按定义帧速与输出帧速的比值抽帧；"
                "\n输出图片序列"
            ),
        )

    def create_panel(self):
        # 与格式化节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.sample_frames(
            cls.sequence(inputs),
            in_fps=int(params["input_fps"]),
            out_fps=int(params["output_fps"]),
        )


class ChannelSplitNode(SequenceNode):
    """RGBA 通道分离：输入一个序列，输出红/绿/蓝/透明度四个序列（均为灰度图）。"""

    NODE_NAME = "RGBA通道分离"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "channel_split", self.NODE_NAME, NodeCategory.CHANNEL,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(
                    PortDefinition("R", PortType.SEQUENCE, show_name=True),
                    PortDefinition("G", PortType.SEQUENCE, show_name=True),
                    PortDefinition("B", PortType.SEQUENCE, show_name=True),
                    PortDefinition("A", PortType.SEQUENCE, show_name=True),
                ),
            ),
            help=(
                "输入图片序列\n"
                "把 RGBA 四个通道分离为四个独立序列。\n"
                "输出四个图片序列"
            ),
        )

    def create_panel(self):
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        red, green, blue, alpha = backend.split_channels(cls.sequence(inputs))
        return MultiOutput({
            "R": red,
            "G": green,
            "B": blue,
            "A": alpha,
        })


class ChannelMergeNode(SequenceNode):
    """RGBA 通道合并：红/绿/蓝/透明度四路序列 → 一个 RGBA 序列（与通道分离互逆）。"""

    NODE_NAME = "RGBA通道合并"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "channel_merge", self.NODE_NAME, NodeCategory.CHANNEL,
                inputs=(
                    PortDefinition("R", PortType.SEQUENCE, show_name=True),
                    PortDefinition("G", PortType.SEQUENCE, show_name=True),
                    PortDefinition("B", PortType.SEQUENCE, show_name=True),
                    PortDefinition("A", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
            ),
            help=(
                "输入图片序列RGBA\n"
                "透明度通道未连接时按不透明处理（alpha=255）；\n"
                "各通道序列长度必须一致。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与格式化/通道分离节点一致：可拖动滑条逐帧预览合并结果。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        # 输入按端口定义顺序占位（未连接为 None）：红/绿/蓝/透明度。
        red, green, blue, alpha = (inputs + [None] * 4)[:4]
        return backend.merge_channels(red, green, blue, alpha)


class AlphaSplitNode(SequenceNode):
    """A通道提取：输入 RGBA 序列 → 输出 alpha 通道灰度序列（只物化 1 份缓存）。

    与「RGBA通道分离」的透明度通道语义一致，但不额外物化红/绿/蓝三份
    通道缓存——只想提取 alpha 时无需为 RGBA 分离的 4 份缓存付账。
    """

    NODE_NAME = "A通道提取"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "alpha_split", self.NODE_NAME, NodeCategory.CHANNEL,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("透明度通道", PortType.SEQUENCE),),
            ),
            help=(
                "输入图片序列\n"
                "提取 alpha（透明度）通道为灰度序列\n"
                "输出透明度通道序列"
            ),
        )

    def create_panel(self):
        # 与通道分离节点一致：可拖动滑条逐帧预览 alpha 灰度序列。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.split_alpha(cls.sequence(inputs))


class AlphaMergeNode(SequenceNode):
    """A通道合并：RGB 序列 + alpha 灰度序列 → RGBA 序列（与 A通道分离 互逆）。"""

    NODE_NAME = "A通道合并"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "alpha_merge", self.NODE_NAME, NodeCategory.CHANNEL,
                inputs=(
                    PortDefinition("RGB序列", PortType.SEQUENCE, show_name=True),
                    PortDefinition("透明度通道", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
            ),
            help=(
                "输入图片序列 RGB序列、透明度通道\n"
                "把 RGB 序列的彩色通道与透明度通道的灰度值合并为 RGBA 序列\n"
                "透明度通道未连接时按不透明处理（alpha=255）；\n"
                "长度/帧尺寸须一致。\n"
                "输出图片序列"
            ),
        )

    def create_panel(self):
        # 与通道合并节点一致：可拖动滑条逐帧预览合并结果。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        # 输入按端口定义顺序占位（未连接为 None）：RGB序列/透明度通道。
        rgb, alpha = (inputs + [None] * 2)[:2]
        return backend.merge_alpha(rgb, alpha)


class PaletteViewNode(StudioNode):
    """gif调色板查看：分析类节点，可接清单或序列，无输出。"""

    NODE_NAME = "gif调色板查看"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "palette_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                inputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("序列图片", PortType.SEQUENCE),
                ),
            ),
            help=(
                "输入图片序列/格式化清单\n"
                "查看图片序列及 GIF 的调色板，可能不准确，不支持视频；"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = next((value for value in inputs if isinstance(value, MediaManifest)), None)
        sequence = next((value for value in inputs if isinstance(value, SequenceArtifact)), None)
        colors, has_transparency = backend.analysis_palette(manifest, sequence)
        swatch = backend.palette_swatch(colors, has_transparency)
        return AnalysisResult(
            swatch, {"颜色数": len(colors), "含透明": "是" if has_transparency else "否"}
        )


class ResolutionViewNode(StudioNode):
    """图片1:1分辨率查看：分析类节点，预览框按 1:1 原始像素显示；序列可滑条逐帧查看。"""

    NODE_NAME = "图片1:1分辨率查看"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "res1to1_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                inputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("序列图片", PortType.SEQUENCE),
                ),
                params=(BoolParam("transparent_bg", "透明背景", default=False),),
            ),
            help=(
                "输入图片序列/格式化清单\n"
                "完全按素材原始像素尺寸 1:1 显示，不缩放、不裁剪。\n"
                "便于观察序列的透明通道。"
            ),
        )

    def create_panel(self):
        # 序列输入可逐帧滑条查看；GIF 清单走 QMovie 播放；预览框 1:1 不缩放；
        # 「透明背景」勾选框为纯显示选项（只刷新预览框背景色，不触发运行）。
        return ParameterPanel(
            self.definition, scrub_frames=True, preview_1to1=True,
            preview_bg_param="transparent_bg",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = next((value for value in inputs if isinstance(value, MediaManifest)), None)
        sequence = next((value for value in inputs if isinstance(value, SequenceArtifact)), None)
        if manifest is not None and manifest.kind is MediaKind.ANIMATED_IMAGE:
            # GIF：直接返回源 GIF，预览按 1:1 播放动画（QMovie），无滑条。
            path = manifest.sources[0]
            frames: tuple[str, ...] = ()
        elif sequence is not None and sequence.frames:
            # 序列：滑条逐帧 1:1 查看全部帧。
            path = sequence.frames[0]
            frames = tuple(sequence.frames)
        elif manifest is not None and manifest.kind is MediaKind.STATIC_SEQUENCE:
            # 静态图片序列清单：仅当未被裁剪/截取/缩放修改时，源文件本身即
            # 原始帧，可滑条逐张 1:1 查看；已被修改（预览≠原始帧）时只显示
            # 预览首帧，避免滑条内容与预览不一致。
            untouched = (
                manifest.crop == CropSpec()
                and manifest.start is None
                and manifest.end is None
                and manifest.scale_percent == 100
            )
            if untouched and manifest.sources:
                path = manifest.sources[0]
                frames = tuple(manifest.sources)
            else:
                path = backend.analysis_first_frame(manifest, sequence)
                frames = ()
        else:
            # 视频清单等：仅取代表性首帧，无滑条。
            path = backend.analysis_first_frame(manifest, sequence)
            frames = ()
        with Image.open(path) as image:
            size = f"{image.width} × {image.height}"
        return AnalysisResult(path, {"分辨率": size}, frames=frames)


class GifAnalysisNode(StudioNode):
    """gif优化分析：分析类节点，特殊解码——按文件实际存储结构逐帧查看
    透明优化/帧优化的实际情况（与普通播放器的 coalesce 合成结果不同）。"""

    NODE_NAME = "gif优化分析"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_analysis_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    ChoiceParam("view_mode", "解码方式", default="存储帧", choices=("存储帧", "合成帧")),
                    BoolParam("transparent_bg", "透明背景", default=False),
                ),
            ),
            help=(
                "输入格式化清单（GIF 文件）\n"
                "特殊解码：按文件实际存储结构逐帧 1:1 查看，\n"
                "直观呈现 gif 在帧优化（局部帧仅存变化区域）与\n"
                "透明优化（帧间未变化像素置透明）方面的实际情况；\n"
                "解码方式：存储帧=按文件实际存储（默认），合成帧=coalesce 完整帧供对照；\n"
                "透明背景：勾选后预览框改用绿幕/品红或棋盘格底纹，便于观察透明像素。"
            ),
        )

    def create_panel(self):
        # 存储帧逐帧 1:1 查看（滑条逐帧）；「透明背景」勾选框为纯显示选项。
        return ParameterPanel(
            self.definition, scrub_frames=True, preview_1to1=True,
            preview_bg_param="transparent_bg",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.require_input(inputs)
        if not isinstance(manifest, MediaManifest):
            raise ValueError("gif优化分析：输入必须是格式化清单")
        mode = "coalesced" if params.get("view_mode") == "合成帧" else "stored"
        path, frames, metadata = backend.analysis_gif_frames(manifest, mode=mode)
        return AnalysisResult(path, metadata, frames=frames)


class IcoAnalysisNode(StudioNode):
    """ico分辨率查看：分析类节点，把清单携带的各分辨率帧合成为 1:1 拼贴图，
    在预览窗口显示此 ico 包含的所有分辨率的内容。"""

    NODE_NAME = "ico分辨率查看"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ico_analysis_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
            ),
            help=(
                "输入格式化清单（ico 合成输出的各分辨率帧）\n"
                "在预览窗口 1:1 显示此 ico 包含的所有分辨率的内容（拼贴图，不缩放），\n"
                "透明区域透出棋盘格底纹；元数据列出各分辨率。"
            ),
        )

    def create_panel(self):
        # 拼贴图按原始像素尺寸 1:1 显示（框 = 拼贴图尺寸，不缩放）。
        return ParameterPanel(self.definition, preview_1to1=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.require_input(inputs)
        if not isinstance(manifest, MediaManifest):
            raise ValueError("ico分辨率查看：输入必须是格式化清单")
        path, metadata = backend.analysis_ico_montage(manifest)
        return AnalysisResult(path, metadata)


class PngExportNode(SequenceNode):
    NODE_NAME = "格式化 PNG 输出"

    # 导出终端节点的框架契约（与 GifExportNode 一致，ui.py 据此分派导出）。
    EXPORT_KIND = "png"                  # 导出类型（ui.export_node 按此分派）
    CACHE_FILENAME = "preview_frames"    # 运行写入本节点工作区的固定缓存目录

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "png_export", self.NODE_NAME, NodeCategory.OUTPUT,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
            ),
            help="输入图片序列\n把上游 RGBA PNG 序列输出到所选文件夹。",
        )

    def create_panel(self):
        # 与 gif 合成节点一致：运行写入本节点缓存，导出按钮弹框选择目标路径。
        return ParameterPanel(self.definition, export_enabled=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        # 无路径参数：始终写入本节点工作区的固定缓存目录 preview_frames/，
        # 导出按钮把其中的帧复制到用户选择的目录（默认前缀 sequence_）。
        # 重新运行时先清空该固定缓存，避免残留上一轮的旧帧（导出会一并复制）。
        cache_dir = backend.workspace / cls.CACHE_FILENAME
        backend._remove_path(cache_dir)
        return backend.export_pngs(cls.sequence(inputs), cache_dir)


# 唯一的有序具体类注册表：目录与按 kind 查找一律由它派生，不再维护平行全局映射。
NODE_CLASSES: tuple[type[StudioNode], ...] = (
    VideoInputNode,
    ImageSequenceInputNode,
    GifInputNode,
    BlankSequenceNode,
    GradientSequenceNode,
    TimeTrimNode,
    FrameTrimNode,
    CropNode,
    FormatNode,
    BrightnessNode,
    SaturationNode,
    HueNode,
    ColorBalanceNode,
    BinarizeNode,
    GrayscaleNode,
    ContrastNode,
    InvertNode,
    SuperKeyNode,
    RotateNode,
    AspectRatioNode,
    PingPongNode,
    SequenceAddNode,
    SequenceTrimNode,
    ResolutionAlignNode,
    LengthAlignNode,
    IconComposeNode,
    GifExportNode,
    GifOptimizeNode,
    DitherNode,
    ColorQuantizeNode,
    SamplingNode,
    ChannelSplitNode,
    ChannelMergeNode,
    AlphaSplitNode,
    AlphaMergeNode,
    PngExportNode,
    PaletteViewNode,
    ResolutionViewNode,
    GifAnalysisNode,
    IcoAnalysisNode,
)

# 派生缓存：声明只存在于实例上（GBT43504/TestModule 式 super().__init__ 注入），
# 因此目录函数按 TestModuleLib.get_all_test() 的方式实例化每个具体类一次来读取声明。
# 这是由 NODE_CLASSES 派生的缓存，不是平行维护的注册表。
_definitions_by_class_cache: dict[type[StudioNode], NodeDefinition] | None = None
# 节点帮助文本（实例上的 help）缓存：与定义缓存共用同一份实例化，不重复建节点。
_help_by_kind_cache: dict[str, str] | None = None


def _definitions_by_class() -> dict[type[StudioNode], NodeDefinition]:
    global _definitions_by_class_cache, _help_by_kind_cache
    if _definitions_by_class_cache is None:
        instances = {node_class: node_class() for node_class in NODE_CLASSES}
        _definitions_by_class_cache = {
            node_class: instance.definition for node_class, instance in instances.items()
        }
        _help_by_kind_cache = {instance.KIND: instance.help for instance in instances.values()}
    return _definitions_by_class_cache


def node_help_by_kind(kind: str) -> str:
    """按稳定 kind 解析节点帮助文本（实例上的 help，记忆化缓存）。

    与 ``_definitions_by_class`` 共用同一份实例化，不额外创建节点。
    """
    global _help_by_kind_cache
    if _help_by_kind_cache is None:
        _definitions_by_class()
    return _help_by_kind_cache[kind]


def node_class_by_kind(kind: str) -> type[StudioNode]:
    """按稳定 kind 解析具体节点 class（替代 NODE_CLASSES_BY_KIND 全局映射）。"""
    for node_class, definition in _definitions_by_class().items():
        if definition.kind == kind:
            return node_class
    raise KeyError(kind)


def node_definitions() -> tuple[NodeDefinition, ...]:
    """按注册顺序返回全部节点定义（替代 NODE_DEFINITIONS 全局元组）。"""
    return tuple(_definitions_by_class()[node_class] for node_class in NODE_CLASSES)


def definition_by_kind(kind: str) -> NodeDefinition:
    """按稳定 kind 解析节点定义（替代 DEFINITIONS_BY_KIND 全局映射）。"""
    return _definitions_by_class()[node_class_by_kind(kind)]
