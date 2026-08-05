from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

from .backend import MediaBackend
from .domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact
from .node_base import (
    NodeCategory,
    NodeDefinition,
    ParameterPanel,
    ParamDefinition as P,
    PortDefinition,
    PortType,
    StudioNode,
)
from .sequence import discover_numbered_sequence

M = PortDefinition("格式化清单", PortType.MANIFEST)
S = PortDefinition("序列图片", PortType.SEQUENCE)


class InputNode(StudioNode):
    MEDIA_KIND: MediaKind

    @classmethod
    def execute(cls, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> MediaManifest:
        path = params.get("path", "")
        if not path:
            raise ValueError("请选择输入文件")
        return MediaManifest(cls.MEDIA_KIND, cls.resolve_sources(path))

    @classmethod
    def resolve_sources(cls, path: str) -> tuple[str, ...]:
        return (str(Path(path)),)


class VideoInputNode(InputNode):
    NODE_NAME = "视频输入"
    MEDIA_KIND = MediaKind.VIDEO
    HELP = "选择单个视频文件，输出轻量格式化清单。媒体不会在连线上以内存帧传递。"
    DEFINITION = NodeDefinition(
        "video_input", NODE_NAME, NodeCategory.INPUT, outputs=(M,),
        params=(P("path", "视频文件", "video", ""),),
    )


class ImageSequenceInputNode(InputNode):
    NODE_NAME = "静态图片序列输入"
    MEDIA_KIND = MediaKind.STATIC_SEQUENCE
    HELP = "选择文件名末尾带连续数字的任意一帧，自动发现同前后缀图片并按数字排序。"
    DEFINITION = NodeDefinition(
        "image_sequence_input", NODE_NAME, NodeCategory.INPUT, outputs=(M,),
        params=(P("path", "序列首图", "image", ""),),
    )

    @classmethod
    def resolve_sources(cls, path: str) -> tuple[str, ...]:
        return tuple(str(item) for item in discover_numbered_sequence(path))


class GifInputNode(InputNode):
    NODE_NAME = "gif输入"
    MEDIA_KIND = MediaKind.ANIMATED_IMAGE
    HELP = "选择单个 GIF。格式化时由 ImageMagick coalesce 解包全部帧为完整 RGBA PNG。"
    DEFINITION = NodeDefinition(
        "gif_input", NODE_NAME, NodeCategory.INPUT, outputs=(M,),
        params=(P("path", "GIF 文件", "gif", ""),),
    )


class ManifestNode(StudioNode):
    @classmethod
    def manifest(cls, inputs: list[Any]) -> MediaManifest:
        return cls.require_input(inputs)


class TrimNode(ManifestNode):
    NODE_NAME = "时间 / 帧位截取"
    HELP = "按秒或帧编号限制范围，并设置恒定采样帧率。结束值 0 表示直到结尾。"
    DEFINITION = NodeDefinition(
        "trim", NODE_NAME, NodeCategory.PREFORMAT, inputs=(M,), outputs=(M,),
        params=(
            P("range_mode", "范围单位", "choice", "time", choices=("time", "frame")),
            P("start", "开始", "float", 0.0, 0),
            P("end", "结束（0=末尾）", "float", 0.0, 0),
            P("sample_fps", "采样帧率", "float", 12.0, 0.1, 120),
        ),
    )

    @classmethod
    def execute(cls, inputs, params, backend):
        end = float(params["end"])
        return replace(
            cls.manifest(inputs),
            range_mode=params["range_mode"],
            start=float(params["start"]),
            end=end or None,
            sample_fps=float(params["sample_fps"]),
        )


class CropNode(ManifestNode):
    NODE_NAME = "画面裁剪"
    HELP = "用左、上、右、下百分比裁剪。必须满足左<右、上<下。"
    DEFINITION = NodeDefinition(
        "crop", NODE_NAME, NodeCategory.PREFORMAT, inputs=(M,), outputs=(M,),
        params=(
            P("left", "左 %", "float", 0.0, 0, 99),
            P("top", "上 %", "float", 0.0, 0, 99),
            P("right", "右 %", "float", 100.0, 1, 100),
            P("bottom", "下 %", "float", 100.0, 1, 100),
        ),
    )

    @classmethod
    def execute(cls, inputs, params, backend):
        crop = CropSpec(*(float(params[name]) / 100 for name in ("left", "top", "right", "bottom")))
        return replace(cls.manifest(inputs), crop=crop)


class FormatNode(ManifestNode):
    """Name intentionally kept stable because NodeGraphQt serializes it."""

    NODE_NAME = "格式化"
    HELP = "真正解码并物化为磁盘 RGBA PNG 序列；分辨率百分比跟随此节点。"
    DEFINITION = NodeDefinition(
        "format", NODE_NAME, NodeCategory.FORMAT, inputs=(M,), outputs=(S,),
        params=(P("scale_percent", "解码分辨率 %", "int", 100, 1, 100),),
    )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = replace(cls.manifest(inputs), scale_percent=int(params["scale_percent"]))
        return backend.format_manifest(manifest)


class SequenceNode(StudioNode):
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
    HELP = "调整序列亮度。0 为不变，负值变暗，正值变亮。"
    DEFINITION = NodeDefinition(
        "brightness", NODE_NAME, NodeCategory.PROCESS, inputs=(S,), outputs=(S,),
        params=(P("amount", "亮度", "float", 0.0, -100, 100),),
    )


class SaturationNode(ColorAdjustmentNode):
    NODE_NAME = "饱和度调整"
    CHANNEL = "saturation"
    HELP = "调整颜色饱和度。-100 为灰度，0 为不变。"
    DEFINITION = NodeDefinition(
        "saturation", NODE_NAME, NodeCategory.PROCESS, inputs=(S,), outputs=(S,),
        params=(P("amount", "饱和度", "float", 0.0, -100, 200),),
    )


class HueNode(ColorAdjustmentNode):
    NODE_NAME = "色相调整"
    CHANNEL = "hue"
    HELP = "旋转色相，范围 -180° 到 180°。"
    DEFINITION = NodeDefinition(
        "hue", NODE_NAME, NodeCategory.PROCESS, inputs=(S,), outputs=(S,),
        params=(P("amount", "色相", "float", 0.0, -180, 180),),
    )


class ColorBalanceNode(SequenceNode):
    NODE_NAME = "色彩平衡调整"
    HELP = "分别缩放红、绿、蓝通道，同时保留 Alpha。"
    DEFINITION = NodeDefinition(
        "color_balance", NODE_NAME, NodeCategory.PROCESS, inputs=(S,), outputs=(S,),
        params=(
            P("red", "红", "float", 0.0, -100, 100),
            P("green", "绿", "float", 0.0, -100, 100),
            P("blue", "蓝", "float", 0.0, -100, 100),
        ),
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
        return SequenceArtifact(tuple(paths), artifact.fps, artifact.width, artifact.height, True, str(output))


class PingPongNode(SequenceNode):
    NODE_NAME = "序列往复"
    HELP = "把逆序帧附加到原序列，形成往复动画。"
    DEFINITION = NodeDefinition("ping_pong", NODE_NAME, NodeCategory.PROCESS, inputs=(S,), outputs=(S,))

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.ping_pong(cls.sequence(inputs))


class GifExportNode(SequenceNode):
    NODE_NAME = "GIF 合成"
    HELP = "运行时先写入专用缓存 GIF 供预览；只有点击“导出到指定路径”才写用户文件。"
    DEFINITION = NodeDefinition(
        "gif_export", NODE_NAME, NodeCategory.OUTPUT, inputs=(S,),
        params=(
            P("path", "输出 GIF", "save_gif", ""),
            P("fps", "帧速", "float", 12.0, 0.1, 100),
            P("size_percent", "尺寸 %", "int", 100, 1, 100),
            P("colors", "颜色数", "int", 256, 2, 256),
            P("dither", "半调", "choice", "FloydSteinberg", choices=("FloydSteinberg", "Riemersma", "None")),
            P("optimize", "帧/透明优化", "bool", True),
        ),
    )

    def create_panel(self):
        return ParameterPanel(self.DEFINITION, export_enabled=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        if not params.get("path"):
            raise ValueError("请选择 GIF 输出路径")
        return backend.export_gif(
            cls.sequence(inputs), params["path"], fps=float(params["fps"]),
            colors=int(params["colors"]), dither=params["dither"], optimize=bool(params["optimize"]),
            width_percent=int(params["size_percent"]),
        )


class PngExportNode(SequenceNode):
    NODE_NAME = "格式化 PNG 输出"
    HELP = "把上游 RGBA PNG 序列复制到所选文件夹。"
    DEFINITION = NodeDefinition(
        "png_export", NODE_NAME, NodeCategory.OUTPUT, inputs=(S,),
        params=(P("path", "输出文件夹", "directory", ""),),
    )

    @classmethod
    def execute(cls, inputs, params, backend):
        if not params.get("path"):
            raise ValueError("请选择 PNG 输出文件夹")
        return backend.export_pngs(cls.sequence(inputs), params["path"])


NODE_CLASSES = (
    VideoInputNode,
    ImageSequenceInputNode,
    GifInputNode,
    TrimNode,
    CropNode,
    FormatNode,
    BrightnessNode,
    SaturationNode,
    HueNode,
    ColorBalanceNode,
    PingPongNode,
    GifExportNode,
    PngExportNode,
)
NODE_CLASSES_BY_KIND = {node_class.DEFINITION.kind: node_class for node_class in NODE_CLASSES}
NODE_DEFINITIONS = tuple(node_class.DEFINITION for node_class in NODE_CLASSES)
DEFINITIONS_BY_KIND = {definition.kind: definition for definition in NODE_DEFINITIONS}
NODE_HELP = {node_class.DEFINITION.kind: node_class.HELP for node_class in NODE_CLASSES}
