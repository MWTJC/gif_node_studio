"""分析节点：调色板查看/1:1 查看/GIF 分析/ico 分析（输出图片产物）。"""

from __future__ import annotations

from typing import Any
from PIL import Image
import qtawesome as qta
from ..core.domain import AnalysisResult, CropSpec, MediaKind, MediaManifest, SequenceArtifact
from .definitions import (
    BoolParam,
    ChoiceParam,
    IntParam,
    NodeCategory,
    NodeDefinition,
    PanelSpec,
    PortDefinition,
    PortType,
)
from .icon_resource import category_icon
from .metadata_spec import ANALYSIS_META
from .node_base import StudioNode
from .parameter_panel import ParameterPanel

class PaletteViewNode(StudioNode):
    """GIF 调色板查看：分析类节点，可接清单或序列，无输出。

    处理：
    - GIF 清单（ANIMATED_IMAGE）：逐帧**生效色表**（局部色表优先/全局色表
      兜底）→ 每帧固定 16×16 色块图，帧滑条逐帧查看（ADR-0126）；
    - 序列/静态清单：整序列像素统计（>256 色报错）→ 单张色块图；
    参数：无
    组件：帧滑条 + 1:1 预览（PanelSpec.scrub_frames, preview_1to1）
    """

    NODE_NAME = "GIF 调色板查看"

    # 分析节点：基础字段=预览文件信息，指标运行时追加（ADR-0142）。
    METADATA_SPEC = ANALYSIS_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "palette_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                keywords=("palette", "颜色表", "查看器", "色表"),
                icon=category_icon(NodeCategory.ANALYSIS, "mdi6.checkerboard"),
                inputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("序列图片", PortType.SEQUENCE),
                ),
                panel=PanelSpec(scrub_frames=True, preview_1to1=True),
            ),
            help=(
                "输入图片序列/格式化清单\n"
                "查看调色板：GIF 按帧滑条逐帧查看每帧用到的颜色；普通序列统计整段颜色\n"
                "输出色板图（预览框按原始像素 1:1 显示）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = next((value for value in inputs if isinstance(value, MediaManifest)), None)
        sequence = next((value for value in inputs if isinstance(value, SequenceArtifact)), None)
        if manifest is not None and manifest.kind is MediaKind.ANIMATED_IMAGE:
            # GIF：逐帧生效色表 + 帧滑条（gifski 式每帧独立局部色表逐帧可查）。
            first, frames, metadata = backend.analysis_palette_frames(manifest)
            return AnalysisResult(first, metadata, frames)
        colors, has_transparency = backend.analysis_palette(manifest, sequence)
        swatch = backend.palette_swatch(colors, has_transparency)
        return AnalysisResult(
            swatch, {"颜色数": len(colors), "含透明": "是" if has_transparency else "否"}
        )




class ResolutionViewNode(StudioNode):
    """图片1:1分辨率查看：分析类节点，预览框按 1:1 原始像素显示；序列可滑条逐帧查看。

    处理：backend.analysis_first_frame / 源文件直接引用（GIF QMovie 播放、序列滑条）
    参数：transparent_bg（BoolParam 勾选框，纯显示）
    组件：帧滑条 + 1:1 预览 + 透明背景显示
          （PanelSpec.scrub_frames, preview_1to1, preview_bg_param）
    """

    NODE_NAME = "图片1:1分辨率查看"

    # 分析节点：基础字段=预览文件信息，指标运行时追加（ADR-0142）。
    METADATA_SPEC = ANALYSIS_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "res1to1_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                keywords=('像素级', '原尺寸', 'zoom', '细节'),
                icon=category_icon(NodeCategory.ANALYSIS, "mdi.eye-check"),
                inputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("序列图片", PortType.SEQUENCE),
                ),
                params=(BoolParam("transparent_bg", "透明背景", default=True),),
                panel=PanelSpec(scrub_frames=True, preview_1to1=True, preview_bg_param="transparent_bg"),
            ),
            help=(
                "输入图片序列/格式化清单\n"
                "按素材原始像素 1:1 显示，不缩放不裁剪（便于检查细节与透明通道）\n"
                "透明背景：勾选后透明区域以棋盘格/绿幕底纹显示"
            ),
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
    """GIF 优化分析：分析类节点，特殊解码——按文件实际存储结构逐帧查看
    透明优化/帧优化的实际情况（与普通播放器的 coalesce 合成结果不同）。

    处理：backend.analysis_gif_frames(mode=stored/coalesced) → AnalysisResult
    参数：view_mode（ChoiceParam 下拉）、transparent_bg（BoolParam 勾选框，纯显示）
    组件：帧滑条 + 1:1 预览 + 透明背景显示
          （PanelSpec.scrub_frames, preview_1to1, preview_bg_param）
    """

    NODE_NAME = "GIF 优化分析"

    # 分析节点：基础字段=预览文件信息，指标运行时追加（ADR-0142）。
    METADATA_SPEC = ANALYSIS_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_analysis_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                keywords=('体积', '帧数', '统计', '报告'),
                # icon=category_icon(NodeCategory.ANALYSIS),
                icon=qta.icon(  # 手动规定icon
                    "fa6s.square-full", "ph.magnifying-glass", "fa6s.circle", "msc.sparkle",
                    options=[
                        {"color": f"{NodeCategory.ANALYSIS.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (-0.12, -0.12), "scale_factor": 0.4, "color": f"{NodeCategory.ANALYSIS.color}", },
                        {'offset': (-0.12, -0.12), "scale_factor": 0.5, "color": "white", },
                    ],
                ),

                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    ChoiceParam("view_mode", "解码方式", default="存储帧", choices=("存储帧", "合成帧")),
                    BoolParam("transparent_bg", "透明背景", default=False),
                ),
                panel=PanelSpec(scrub_frames=True, preview_1to1=True, preview_bg_param="transparent_bg"),
            ),
            help=(
                "输入格式化清单（GIF 文件）\n"
                "按文件实际存储逐帧查看 GIF 的帧优化/透明优化情况（帧滑条 1:1）：\n"
                "解码方式：存储帧 = 按文件实际存储（默认）；合成帧 = 完整合成帧对照\n"
                "透明背景：勾选后透明区域以棋盘格/绿幕底纹显示"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.require_input(inputs)
        if not isinstance(manifest, MediaManifest):
            raise ValueError("GIF 优化分析：输入必须是格式化清单")
        mode = "coalesced" if params.get("view_mode") == "合成帧" else "stored"
        path, frames, metadata = backend.analysis_gif_frames(manifest, mode=mode)
        return AnalysisResult(path, metadata, frames=frames)




class IcoAnalysisNode(StudioNode):
    """ICO 分辨率查看：分析类节点，把清单携带的各分辨率帧合成为 1:1 拼贴图，
    在预览窗口显示此 ico 包含的所有分辨率的内容。

    处理：backend.analysis_ico_montage → AnalysisResult
    参数：transparent_bg（BoolParam 勾选框，纯显示）
    组件：1:1 预览 + 透明背景显示（PanelSpec.preview_1to1, preview_bg_param）
    """

    NODE_NAME = "ICO 分辨率查看"

    # 分析节点：基础字段=预览文件信息，指标运行时追加（ADR-0142）。
    METADATA_SPEC = ANALYSIS_META

    str_ico_center = -0.12

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ico_analysis_view", self.NODE_NAME, NodeCategory.ANALYSIS,
                keywords=('图标', '尺寸', 'icon'),
                # icon=category_icon(NodeCategory.ANALYSIS),
                icon=qta.icon(  # 手动规定icon
                    "fa6s.square-full", "ph.magnifying-glass", "fa6s.circle", "mdi.alpha-i", "mdi.alpha-c", "mdi.alpha-o",
                    options=[
                        {"color": f"{NodeCategory.ANALYSIS.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (-0.13, -0.12), "scale_factor": 0.5, "color": f"{NodeCategory.ANALYSIS.color}", },
                        {'offset': (self.str_ico_center-0.12, -0.12), "scale_factor": 0.5, "color": "white", },
                        {'offset': (self.str_ico_center, -0.12), "scale_factor": 0.5, "color": "white", },
                        {'offset': (self.str_ico_center+0.14, -0.12), "scale_factor": 0.5, "color": "white", },
                    ],
                ),
                inputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    BoolParam("transparent_bg", "透明背景", default=True),
                ),
                panel=PanelSpec(preview_1to1=True, preview_bg_param="transparent_bg"),
            ),
            help=(
                "输入格式化清单（ICO 合成输出的各分辨率帧）\n"
                "把图标包含的所有分辨率按原始像素拼贴显示（不缩放），透明区域棋盘格底纹\n"
                "元数据列出各分辨率"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = cls.require_input(inputs)
        if not isinstance(manifest, MediaManifest):
            raise ValueError("ICO 分辨率查看：输入必须是格式化清单")
        path, metadata = backend.analysis_ico_montage(manifest)
        return AnalysisResult(path, metadata)


class ArtifactMetricsNode(StudioNode):
    """伪影诊断：分析类节点，度量源侧伪影（振铃白边/边缘软硬/抖动杂色），
    可把伪影位置叠加在首采样帧上（红=亮侧过冲、蓝=孤立斑点）。

    处理：backend.artifact_metrics(samples=..., heatmap=...)
    参数：samples（IntParam 滑条+数值框，0..200，0=全部帧）、heatmap（BoolParam 勾选框）
    组件：1:1 预览（PanelSpec.preview_1to1）
    """

    NODE_NAME = "伪影诊断"

    # 分析节点：基础字段=预览文件信息，指标运行时追加（ADR-0142）。
    METADATA_SPEC = ANALYSIS_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "artifact_metrics", self.NODE_NAME, NodeCategory.ANALYSIS,
                keywords=('指标', '过冲', '噪点', '白边', 'metrics', '质量'),
                icon=category_icon(NodeCategory.ANALYSIS, "mdi.chart-line"),
                inputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("序列图片", PortType.SEQUENCE),
                ),
                params=(
                    IntParam("samples", "采样帧数", default=8, minimum=0, maximum=200),
                    BoolParam("heatmap", "伪影热力图", default=False),
                ),
                panel=PanelSpec(preview_1to1=True),
            ),
            help=(
                "输入图片序列/格式化清单（GIF）\n"
                "度量源侧伪影，用来判断这一版是不是比原版好：色数、平坦区杂色、振铃白边、边缘软硬、孤立斑点\n"
                "采样帧数：参与统计的帧数（0 = 全部帧）；伪影热力图：勾选后预览用红点标出亮侧过冲、蓝点标出孤立斑点\n"
                "输出预览图（不产生序列；各项数值见元数据）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        manifest = next((value for value in inputs if isinstance(value, MediaManifest)), None)
        sequence = next((value for value in inputs if isinstance(value, SequenceArtifact)), None)
        return backend.artifact_metrics(
            manifest,
            sequence,
            samples=int(params["samples"]),
            heatmap=bool(params["heatmap"]),
        )
