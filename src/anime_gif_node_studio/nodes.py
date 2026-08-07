from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

from .backend import MediaBackend
from .domain import CropSpec, MediaKind, MediaManifest, SequenceArtifact
from .media_info import source_frame_count, video_duration_seconds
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
                params=(P("path", "视频文件", "video", ""),),
            ),
            help="选择单个视频文件，输出轻量格式化清单。媒体不会在连线上以内存帧传递。",
        )


class ImageSequenceInputNode(InputNode):
    NODE_NAME = "静态图片序列输入"
    MEDIA_KIND = MediaKind.STATIC_SEQUENCE

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "image_sequence_input", self.NODE_NAME, NodeCategory.INPUT,
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(P("path", "序列首图", "image", ""),),
            ),
            help="选择文件名末尾带连续数字的任意一帧，自动发现同前后缀图片并按数字排序。",
        )

    @classmethod
    def resolve_sources(cls, path: str) -> tuple[str, ...]:
        return tuple(str(item) for item in discover_numbered_sequence(path))


class GifInputNode(InputNode):
    NODE_NAME = "gif输入"
    MEDIA_KIND = MediaKind.ANIMATED_IMAGE

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_input", self.NODE_NAME, NodeCategory.INPUT,
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(P("path", "GIF 文件", "gif", ""),),
            ),
            help="选择单个 GIF。格式化时由 ImageMagick coalesce 解包全部帧为完整 RGBA PNG。",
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
                    P("start", "开始 %", "float", 0.0, 0, 100),
                    P("duration", "持续秒数", "float", 5.0, 0.1, 3600, widget="spin"),
                ),
            ),
            help="滑条选择起点百分比，数值框指定持续秒数；仅支持视频输入。运行后预览框显示截取起点帧。",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.manifest(inputs)
        if manifest.kind is not MediaKind.VIDEO:
            raise ValueError("时间截取仅支持视频输入，当前输入为不支持的类型")
        duration = video_duration_seconds(manifest.sources[0])
        if not duration:
            raise ValueError("无法获取视频总时长，无法按百分比截取")
        start = float(params["start"]) / 100.0 * duration
        end = start + float(params["duration"])
        if manifest.range_mode == "time":
            # 与前级时间截取合成（取交集），避免后级覆盖前级边界；
            # 若区间无交集，MediaManifest 校验会抛出清晰的错误。
            start = max(float(manifest.start) if manifest.start is not None else 0.0, start)
            upstream_end = float(manifest.end) if manifest.end is not None else float("inf")
            end = min(upstream_end, end)
            if end == float("inf"):
                end = None
        trimmed = replace(manifest, range_mode="time", start=start, end=end)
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
                    P("start", "开始 %", "float", 0.0, 0, 100),
                    P("duration", "持续帧数", "int", 30, 1, 100000, widget="spin"),
                ),
            ),
            help="滑条选择起点百分比，数值框指定持续帧数（整数）；适用于视频、GIF 与静态图片序列。运行后预览框显示截取起点帧。",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.manifest(inputs)
        total = source_frame_count(manifest)
        if not total:
            raise ValueError("无法确定源总帧数，无法按百分比截取")
        start = round(float(params["start"]) / 100.0 * total)
        end = start + int(params["duration"])
        if manifest.range_mode == "frame":
            # 与前级帧位截取合成（取交集），避免后级覆盖前级边界。
            start = max(int(manifest.start) if manifest.start is not None else 0, start)
            upstream_end = int(manifest.end) if manifest.end is not None else None
            if upstream_end is not None:
                end = min(end, upstream_end)
        trimmed = replace(manifest, range_mode="frame", start=start, end=end)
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
                    P("left", "左 %", "float", 0.0, 0, 99),
                    P("top", "上 %", "float", 0.0, 0, 99),
                    P("right", "右 %", "float", 100.0, 1, 100),
                    P("bottom", "下 %", "float", 100.0, 1, 100),
                ),
            ),
            help="用左、上、右、下百分比裁剪。必须满足左<右、上<下。",
        )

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
                params=(
                    P("scale_percent", "解码分辨率 %", "int", 100, 1, 100),
                    P("sample_fps", "采样帧率", "float", 12.0, 0.1, 120),
                ),
            ),
            help="真正解码并物化为磁盘 RGBA PNG 序列；分辨率百分比与采样帧率跟随此节点。",
        )

    def create_panel(self):
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = replace(
            cls.manifest(inputs),
            scale_percent=int(params["scale_percent"]),
            sample_fps=float(params["sample_fps"]),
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
                params=(P("amount", "亮度", "float", 0.0, -100, 100),),
            ),
            help="调整序列亮度。0 为不变，负值变暗，正值变亮。",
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
                params=(P("amount", "饱和度", "float", 0.0, -100, 200),),
            ),
            help="调整颜色饱和度。-100 为灰度，0 为不变。",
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
                params=(P("amount", "色相", "float", 0.0, -180, 180),),
            ),
            help="旋转色相，范围 -180° 到 180°。",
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
                    P("red", "红", "float", 0.0, -100, 100),
                    P("green", "绿", "float", 0.0, -100, 100),
                    P("blue", "蓝", "float", 0.0, -100, 100),
                ),
            ),
            help="分别缩放红、绿、蓝通道，同时保留 Alpha。",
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

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ping_pong", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
            ),
            help="把逆序帧附加到原序列，形成往复动画。",
        )

    def create_panel(self):
        # 与格式化节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.ping_pong(cls.sequence(inputs))


class GifExportNode(SequenceNode):
    NODE_NAME = "GIF 合成"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_export", self.NODE_NAME, NodeCategory.OUTPUT,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    P("path", "输出 GIF", "save_gif", ""),
                    P("fps", "帧速", "float", 12.0, 0.1, 100),
                    P("size_percent", "尺寸 %", "int", 100, 1, 100),
                    P("colors", "颜色数", "int", 256, 2, 256),
                    P("dither", "半调", "choice", "FloydSteinberg", choices=("FloydSteinberg", "Riemersma", "None")),
                    P("optimize", "帧/透明优化", "bool", True),
                ),
            ),
            help="运行时先写入专用缓存 GIF 供预览；只有点击“导出到指定路径”才写用户文件。",
        )

    def create_panel(self):
        # “输出 GIF”路径参数行紧贴在“导出到指定路径”按钮上方。
        return ParameterPanel(self.definition, export_enabled=True, export_path_param="path")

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

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "png_export", self.NODE_NAME, NodeCategory.OUTPUT,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(P("path", "输出文件夹", "directory", ""),),
            ),
            help="把上游 RGBA PNG 序列复制到所选文件夹。",
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        if not params.get("path"):
            raise ValueError("请选择 PNG 输出文件夹")
        return backend.export_pngs(cls.sequence(inputs), params["path"])


# 唯一的有序具体类注册表：目录与按 kind 查找一律由它派生，不再维护平行全局映射。
NODE_CLASSES: tuple[type[StudioNode], ...] = (
    VideoInputNode,
    ImageSequenceInputNode,
    GifInputNode,
    TimeTrimNode,
    FrameTrimNode,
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

# 派生缓存：声明只存在于实例上（GBT43504/TestModule 式 super().__init__ 注入），
# 因此目录函数按 TestModuleLib.get_all_test() 的方式实例化每个具体类一次来读取声明。
# 这是由 NODE_CLASSES 派生的缓存，不是平行维护的注册表。
_definitions_by_class_cache: dict[type[StudioNode], NodeDefinition] | None = None


def _definitions_by_class() -> dict[type[StudioNode], NodeDefinition]:
    global _definitions_by_class_cache
    if _definitions_by_class_cache is None:
        _definitions_by_class_cache = {
            node_class: node_class().definition for node_class in NODE_CLASSES
        }
    return _definitions_by_class_cache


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
