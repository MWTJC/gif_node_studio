from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from PIL import Image

from .backend import POSTERIZE_LEVELS, MediaBackend, ordered_dither_map_names
from .domain import AnalysisResult, CropSpec, MediaKind, MediaManifest, SequenceArtifact, compose_trim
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
                params=(P("scale_percent", "解码分辨率 %", "int", 100, 1, 100),),
            ),
            help=(
                "真正解码并物化为磁盘 RGBA PNG 序列；分辨率百分比跟随此节点。"
                "输出帧率 = 源原生帧率（视频=源帧率，GIF=帧时间换算，静态序列=12）。"
                "如需改帧速/抽帧请在其后接「抽帧」节点。"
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
                    P("fps", "帧速", "float", 12.0, 0.1, 100),
                    P("size_percent", "尺寸 %", "int", 100, 1, 100),
                    P("optimize", "帧/透明优化", "bool", True),
                ),
            ),
            help=(
                "运行时把序列合成为缓存 GIF（preview.gif）供预览；点击“导出…”按钮弹出保存框，"
                "默认文件名 output.gif，直接保存缓存里计算好的 GIF。共享调色板量化固定 256 色；"
                "如需仿色控制请在上游接「仿色节点」。"
            ),
        )

    def create_panel(self):
        return ParameterPanel(self.definition, export_enabled=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        # 无路径参数：始终写入本节点工作区的固定缓存文件 preview.gif，
        # 导出按钮把该文件复制到用户选择的路径。
        return backend.export_gif(
            cls.sequence(inputs), backend.workspace / "preview.gif",
            fps=float(params["fps"]),
            optimize=bool(params["optimize"]),
            width_percent=int(params["size_percent"]),
        )


class DitherNode(SequenceNode):
    """仿色节点：独立处理节点，输入序列 → 输出序列（有序仿色）。"""

    NODE_NAME = "仿色"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "dither", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    P("map", "仿色方式", "choice", "o8x8", choices=ordered_dither_map_names()),
                    P("levels", "均匀色阶", "choice", "6", choices=POSTERIZE_LEVELS),
                    P("colors", "颜色数", "int", 256, 2, 256),
                    P("web_safe", "web安全颜色板", "bool", False),
                ),
            ),
            help=(
                "逐帧有序仿色（MagickOrderedDitherImage），仿色方式 = 阈值图 + 均匀色阶级别："
                "两者组合等价 CLI 的 `-ordered-dither 图,级别`（如 o8x8,6 = 图章 8×8 + 每通道 6 级，"
                "即 6³=216 色）。阈值图下拉包含 ImageMagick 全部官方映射与应用自带 "
                "data/thresholds.xml 中的自定义映射（diag5x5、hlines2x2、hlines2x2a、hlines12x4）；"
                "级别 8,8,4 表示 R/G/B 各 8/8/4 级（332 均匀立方体）。"
                "「颜色数」对整条序列做共享调色板量化（不超过该上限）；"
                "勾选「web安全颜色板」把颜色强制落在 216 色 web-safe 调色板。"
                "仿色只作用于 RGB，Alpha 保留。"
            ),
        )

    def create_panel(self):
        # 与格式化节点一致：可拖动滑条逐帧预览序列图片。
        return ParameterPanel(self.definition, scrub_frames=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.ordered_dither_sequence(
            cls.sequence(inputs), params["map"],
            levels=params["levels"], colors=int(params["colors"]),
            web_safe=bool(params["web_safe"]),
        )


class SamplingNode(SequenceNode):
    """抽帧：按「定义帧速/输出帧速」的比值对序列抽帧（帧率转换）。"""

    NODE_NAME = "抽帧"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sampling", self.NODE_NAME, NodeCategory.PROCESS,
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    P("input_fps", "定义帧速", "int", 30, 1, 100000, widget="spin"),
                    P("output_fps", "输出帧速", "int", 12, 1, 100000, widget="spin"),
                ),
            ),
            help=(
                "按定义帧速与输出帧速的**比值**抽帧（序列 → 序列）："
                "抽帧间隔 = 定义帧速 / 输出帧速（源帧数 / 输出帧），"
                "按目标帧驱动精确取帧（如 30→12 间隔 2.5：取源 0、2、5、8…帧）。"
                "输出帧速 ≥ 定义帧速时不抽帧（不插值放大），保留全部帧并重标帧率；"
                "输出产物帧率 = 输出帧速。"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.sample_frames(
            cls.sequence(inputs),
            in_fps=int(params["input_fps"]),
            out_fps=int(params["output_fps"]),
        )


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
                "查看输入的调色板：GIF 输入读取其颜色表条目（与 GIF 元数据「颜色板颜色数」"
                "一致，含未使用条目）；图片序列输入统计像素 RGB 去重。含透明时附加棋盘格色块，"
                "元数据显示颜色数与是否含透明；颜色数大于 256 时直接报错「不支持」。"
                "仅支持图片序列及 GIF，不支持视频；可接清单或序列，至少连接其一。"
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
    """图片1:1分辨率查看：分析类节点，预览框按 1:1 原始像素显示。"""

    NODE_NAME = "图片1:1分辨率查看"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "res1to1_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                inputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("序列图片", PortType.SEQUENCE),
                ),
            ),
            help=(
                "按 1:1 原始分辨率查看图片（不缩放、不裁剪）：预览框完全按素材"
                "原始像素尺寸显示（超大素材会把预览框撑大，画布可平移缩放）。"
                "GIF 输入直接以原始尺寸 1:1 播放动画；"
                "序列取第 0 帧 / 其他清单取首帧。可接清单或序列，至少连接其一。"
            ),
        )

    def create_panel(self):
        return ParameterPanel(self.definition, preview_1to1=True)

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = next((value for value in inputs if isinstance(value, MediaManifest)), None)
        sequence = next((value for value in inputs if isinstance(value, SequenceArtifact)), None)
        if manifest is not None and manifest.kind is MediaKind.ANIMATED_IMAGE:
            # GIF：直接返回源 GIF，预览按 1:1 播放动画，元数据走 probe_gif（帧数/帧时间/颜色板颜色数）。
            path = manifest.sources[0]
        else:
            path = backend.analysis_first_frame(manifest, sequence)
        with Image.open(path) as image:
            size = f"{image.width} × {image.height}"
        return AnalysisResult(path, {"分辨率": size})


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
    DitherNode,
    SamplingNode,
    PngExportNode,
    PaletteViewNode,
    ResolutionViewNode,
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
