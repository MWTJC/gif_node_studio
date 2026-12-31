"""输出/导出节点：ico 合成、GIF 合成/优化、序列/成品输出（EXPORT_KIND 分派）。

输出类节点**自身定义元数据展示**：覆写 ``StudioNode.describe_output``——
execute 把可读摘要（文件大小等）附到 MultiOutput.metadata，直接透出，
不再逐端口展开/深度探测；PNG 输出返回文件元组，不覆写走默认行为。

输出端口约定（ADR-0187）：导出终端的 SEQUENCE 透传端口已移除——GIF 合成×3 /
WebP / APNG / ICO 合成只输出「格式化清单」（成品文件或尺寸帧清单）。
"""

from __future__ import annotations
import os
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4
import qtawesome as qta

from ..core.domain import MediaKind, MediaManifest, MultiOutput, SequenceArtifact, manifest_format
from ..core.options import (
    FFMPEG_DITHER,
    FFMPEG_STATS_MODE,
    GIFSICLE_COLORMAP,
    GIFSICLE_COLOR_METHOD,
    GIFSICLE_DITHER,
    GIFSICLE_OPTIMIZE,
    GIFSKI_FAST_MODE,
)
from ..media.backend_cache import _remove_path
from ..media.media_info import format_bytes, gif_export_summary, image_dimensions
from .definitions import (
    BoolParam,
    ChoiceParam,
    ColorParam,
    FloatParam,
    IntParam,
    NodeCategory,
    NodeDefinition,
    OutputPathParam,
    PaletteFileParam,
    PanelSpec,
    PortDefinition,
    PortType,
)
from .icon_resource import category_icon
from .metadata_spec import EXPORT_FILE_META, FILE_LIST_META, GIF_EXPORT_META, MetaField, MetadataSpec
from .node_base import StudioNode
from .parameter_panel import ParameterPanel
from .sequence_nodes import SequenceNode

class IconComposeNode(SequenceNode):
    """ICO 合成：把若干单帧序列合成为多尺寸 ICO 图标（ICO 分级）。

    处理：backend.icon_compose + backend.write_ico + MediaManifest 清单输出
    参数：auto_grade（BoolParam 勾选框）
    组件：导出按钮 + 最大尺寸帧预览（无帧滑条：各帧尺寸不唯一、不构成图片序列，
          逐尺寸查看由「ICO 分辨率查看」承担，见 ADR-0144 / ADR-0188）

    - 至少一个输入序列；每个输入序列必须为单帧（长度 ≠ 1 报错）；
    - 「自动分级」勾选（默认）：取分辨率最高的输入，按常见 icon 分辨率
      阶梯逐级缩小（16/24/32/48/64/128/256/512/1024，最小 16×16）；
    - 不勾选：按端口顺序原样输出各输入的单帧（手动提供各尺寸）。
    - 只输出「格式化清单」（各尺寸帧，异尺寸）：可接「ICO 分辨率查看」；
      「格式化」会因分辨率不唯一拒绝（ADR-0188）。
    """

    NODE_NAME = "ICO 合成"

    # 导出终端：实测尺寸 / 文件大小（ADR-0143）。
    METADATA_SPEC = EXPORT_FILE_META

    # 输出类节点框架契约（ui.py 按类属性派生导出按钮分派与固定缓存保留）：
    EXPORT_KIND = "ico"                 # 导出类型（ui.export_node 按此分派）
    CACHE_FILENAME = "preview.ico"      # 运行写入本节点工作区的固定缓存 .ico 文件
    ico_center = 0.0
    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ico_compose", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('图标', 'icon', '导出', '生成'),
                # icon=category_icon(NodeCategory.OUTPUT),  # mdi6.checkbox-blank
                icon=qta.icon(  # 手动规定icon
                    "fa6s.square-full", "mdi6.checkbox-blank", "mdi.alpha-i", "mdi.alpha-c", "mdi.alpha-o",
                    options=[
                        {"color": f"{NodeCategory.OUTPUT.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (self.ico_center - 0.12, 0), "scale_factor": 0.5, "color": f"{NodeCategory.OUTPUT.color}", },
                        {'offset': (self.ico_center, 0), "scale_factor": 0.5, "color": f"{NodeCategory.OUTPUT.color}", },
                        {'offset': (self.ico_center + 0.14, 0), "scale_factor": 0.5, "color": f"{NodeCategory.OUTPUT.color}", },
                    ],
                ),
                inputs=tuple(
                    PortDefinition(f"{res}", PortType.SEQUENCE, show_name=True)
                    for res in [512, 256, 128, 64, 48, 32, 24, 16]
                ),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(BoolParam("auto_grade", "自动分级", default=True),),
                panel=PanelSpec(export_enabled=True),
            ),
            help=(
                "输入若干图片序列（每个序列必须为单帧）\n"
                "把多路单帧合成一个多尺寸 ICO：\n"
                "自动分级：勾选后按常见图标尺寸逐级生成各档；不勾选按端口顺序原样打包\n"
                "可导出到本地文件\n"
                "另输出格式化清单（各分辨率帧），供 ICO 分辨率查看 等分析节点使用"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输出类节点元数据契约：仅关键信息（节点自身定义展示）。

        execute 已把可读摘要（文件大小等）附到 MultiOutput.metadata，直接
        透出，不再逐端口展开/深度探测（大 GIF 的 probe_gif 九字段、序列
        帧数/尺寸对导出节点是噪音）；其余输出形状回落默认行为。
        """
        if isinstance(output, MultiOutput):
            return dict(output.metadata or {})
        return super().describe_output(output)

    @classmethod
    def execute(cls, inputs, params, backend):
        # 多输入节点：未连接的端口在执行计划中占位为 None，后端自行过滤。
        artifact = backend.icon_compose(inputs, auto_grade=bool(params["auto_grade"]))
        # 固定缓存 .ico（导出按钮把该文件复制到用户选择的路径）。
        ico_path = backend.write_ico(artifact, backend.workspace / cls.CACHE_FILENAME)
        # 清单输出端口：把各分辨率帧作为清单源（ICO 分辨率查看 按源逐张 1:1 拼贴）。
        # 预览取最大尺寸帧（多尺寸非序列，ADR-0188）。
        preview = artifact.frames[-1] if artifact.frames else None
        if artifact.frames:
            from PIL import Image

            def _frame_area(path: str) -> int:
                with Image.open(path) as image:
                    return image.width * image.height

            preview = max(artifact.frames, key=_frame_area)
        manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, tuple(artifact.frames), preview=preview)
        # 输出类节点元数据契约：仅关键信息（可读文件大小）——由本节点的
        # describe_output 覆写直接透出，不再逐端口展开。
        # 元数据：实测输出尺寸（ICO 容器最大档）+ 可读文件大小（ADR-0143）。
        return MultiOutput(
            {"格式化清单": manifest},
            metadata={
                "尺寸": f"{artifact.width} × {artifact.height}",
                "文件大小": format_bytes(ico_path.stat().st_size),
            },
        )




class GifExportNode(SequenceNode):
    """GIF 合成。

    处理：backend.export_gif → MultiOutput(序列图片/格式化清单)
    参数：fps（FloatParam 滑条+数值框）、size_percent（IntParam 滑条+数值框）、
          transparent_preview（BoolParam 勾选框，纯显示）
    组件：导出按钮 + 1:1 预览 + 透明背景显示
          （PanelSpec.export_enabled, preview_1to1, preview_bg_param）
    输入端口：帧率 / %（PortType.NUMBER，param=fps / size_percent：连线值覆盖
          「帧速」/「尺寸 %」参数，断线恢复面板值）
    """

    NODE_NAME = "GIF 合成"

    # GIF 导出终端：实测尺寸 / 帧速 / 文件大小（ADR-0143）。
    METADATA_SPEC = GIF_EXPORT_META

    # 导出终端节点的框架契约（ui.py 按类属性派生导出按钮分派与固定缓存保留，
    # 不再平行维护 kind 字符串集合/缓存文件名常量）：
    EXPORT_KIND = "gif"                 # 导出类型（ui.export_node 按此分派）
    CACHE_FILENAME = "preview.gif"      # 运行写入本节点工作区的固定缓存文件

    # 产物自身可播放 → 预览框播放真实产物（ADR-0144）
    PREVIEW_PRODUCT = True

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_export", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('导出', '动图', '编码', 'export'),
                icon=category_icon(NodeCategory.OUTPUT, "mdi6.file-gif-box"),
                inputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("帧率", PortType.NUMBER, show_name=True, param="fps"),
                    PortDefinition("%", PortType.NUMBER, show_name=True, param="size_percent"),
                ),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    FloatParam("fps", "帧速", default=12.0, minimum=0.1, maximum=100),
                    IntParam("size_percent", "尺寸 %", default=100, minimum=1, maximum=100),
                    # 纯显示选项（与「图片1:1分辨率查看」的「透明背景」一致）：
                    # 勾选后预览框改用绿幕/品红色，便于观察透明通道，不触发运行。
                    BoolParam("transparent_preview", "透明预览", default=False),
                ),
                panel=PanelSpec(export_enabled=True, preview_1to1=True, preview_bg_param="transparent_preview"),
            ),
            help=(
                "输入图片序列\n"
                "把图片序列合成 GIF（按原样合成，颜色数/仿色由上游「颜色量化」节点控制）：\n"
                "帧速：动画播放帧率（接入「帧率」数值端口时以连线值为准）\n"
                "尺寸 %：输出宽高比例（接入「%」数值端口时以连线值为准）\n"
                "可导出到本地文件\n"
                "另输出格式化清单（生成的 GIF），供 GIF 优化分析 节点查看存储情况"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输出类节点元数据契约：仅关键信息（节点自身定义展示）。

        execute 已把可读摘要（文件大小等）附到 MultiOutput.metadata，直接
        透出，不再逐端口展开/深度探测（大 GIF 的 probe_gif 九字段、序列
        帧数/尺寸对导出节点是噪音）；其余输出形状回落默认行为。
        """
        if isinstance(output, MultiOutput):
            return dict(output.metadata or {})
        return super().describe_output(output)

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
        # 清单输出端口：携带生成的 gif 文件路径（GIF 优化分析 按文件结构解码）。
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(path),))
        # 输出类节点元数据契约：仅关键信息（可读文件大小）——由本节点的
        # describe_output 覆写直接透出。
        return MultiOutput(
            {"格式化清单": manifest},
            metadata={**gif_export_summary(path), "文件大小": format_bytes(path.stat().st_size)},
        )




class GifExportFfmpegNode(SequenceNode):
    """GIF 合成(FFmpeg)：PyAV 进程内 palettegen/paletteuse 管线（见[关键 ADR-0100]）。

    处理：backend.export_gif_ffmpeg → MultiOutput(序列图片/格式化清单)
    参数：fps/size_percent（数值）、max_colors/bayer_scale（IntParam）、
          stats_mode/dither（ChoiceParam 下拉）、diff_mode/transparent_preview（BoolParam 勾选框）
    组件：导出按钮 + 1:1 预览 + 透明背景显示
          （PanelSpec.export_enabled, preview_1to1, preview_bg_param）
    输入端口：帧率 / %（PortType.NUMBER，param=fps / size_percent：连线值覆盖
          「帧速」/「尺寸 %」参数，断线恢复面板值）

    与「GIF 合成」（wand 原样合成）平行：FFmpeg 业界事实标准管线——
    palettegen 对整段序列生成共享调色板（与 wand 共享调色板哲学一致）→
    paletteuse 映射（含仿色）→ gif 编码器；「帧优化」勾选时编码器直接
    产出局部帧（gifsicle -O2 级，无需 gifsicle 后处理）。
    """

    NODE_NAME = "GIF 合成（FFmpeg）"

    # GIF 导出终端：实测尺寸 / 帧速 / 文件大小（ADR-0143）。
    METADATA_SPEC = GIF_EXPORT_META

    # 导出终端节点的框架契约（与 GIF 合成/GIF 优化节点一致）：
    # ui.py 按 EXPORT_KIND="gif" 分派导出，固定缓存 preview.gif。
    EXPORT_KIND = "gif"
    CACHE_FILENAME = "preview.gif"

    # 产物自身可播放 → 预览框播放真实产物（ADR-0144）
    PREVIEW_PRODUCT = True

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_export_ffmpeg", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('导出', '编码', 'export', 'palettegen'),
                icon=category_icon(NodeCategory.OUTPUT, "mdi6.file-gif-box"),
                inputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("帧率", PortType.NUMBER, show_name=True, param="fps"),
                    PortDefinition("%", PortType.NUMBER, show_name=True, param="size_percent"),
                ),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    FloatParam("fps", "帧速", default=12.0, minimum=0.1, maximum=100),
                    IntParam("size_percent", "尺寸 %", default=100, minimum=1, maximum=100),
                    IntParam("max_colors", "颜色数", default=256, minimum=3, maximum=256),
                    ChoiceParam("stats_mode", "调色板统计", options=FFMPEG_STATS_MODE),
                    ChoiceParam("dither", "仿色", options=FFMPEG_DITHER),
                    IntParam("bayer_scale", "Bayer 粒度", default=5, minimum=0, maximum=5,
                             enabled_when=("dither", ("Bayer(有序)",))),
                    BoolParam("diff_mode", "帧优化", default=True),
                    # 纯显示选项（与「GIF 合成」节点一致）：勾选后预览框改用
                    # 绿幕/品红色，便于观察透明通道，不触发运行。
                    BoolParam("transparent_preview", "透明预览", default=False),
                ),
                panel=PanelSpec(export_enabled=True, preview_1to1=True, preview_bg_param="transparent_preview"),
            ),
            help=(
                "输入图片序列\n"
                "用 FFmpeg 管线合成 GIF（整段共享调色板，编码时直接做帧优化）：\n"
                "帧速：动画播放帧率（接入「帧率」数值端口时以连线值为准）；"
                "尺寸 %：输出宽高比例（接入「%」数值端口时以连线值为准）\n"
                "颜色数：调色板大小（3–256）\n"
                "调色板统计：调色板的统计口径（整段/帧间/单帧）\n"
                "仿色：映射调色板时的像素抖动方式\n"
                "Bayer 粒度：仅有序仿色生效的抖动粒度\n"
                "帧优化：编码时只存变化区域（体积更小）\n"
                "透明输入按 GIF 透明语义保留（半透明像素二值化）\n"
                "可导出到本地文件；另输出格式化清单（生成的 GIF）"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输出类节点元数据契约：仅关键信息（节点自身定义展示）。

        execute 已把可读摘要（文件大小等）附到 MultiOutput.metadata，直接
        透出，不再逐端口展开/深度探测（大 GIF 的 probe_gif 九字段、序列
        帧数/尺寸对导出节点是噪音）；其余输出形状回落默认行为。
        """
        if isinstance(output, MultiOutput):
            return dict(output.metadata or {})
        return super().describe_output(output)

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        path = backend.export_gif_ffmpeg(
            artifact, backend.workspace / cls.CACHE_FILENAME,
            fps=float(params["fps"]),
            width_percent=int(params["size_percent"]),
            max_colors=int(params["max_colors"]),
            stats_mode=FFMPEG_STATS_MODE.key_of(params["stats_mode"]),
            dither=FFMPEG_DITHER.key_of(params["dither"]),
            bayer_scale=int(params["bayer_scale"]),
            diff_mode=bool(params["diff_mode"]),
        )
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(path),))
        # 输出类节点元数据契约：仅关键信息（可读文件大小）——由本节点的
        # describe_output 覆写直接透出。
        return MultiOutput(
            {"格式化清单": manifest},
            metadata={**gif_export_summary(path), "文件大小": format_bytes(path.stat().st_size)},
        )



class GifExportGifskiNode(SequenceNode):
    """GIF 合成(gifski)：gifski CLI 编码（每帧独立调色板，见[ADR-0124]）。

    处理：backend.export_gif_gifski → MultiOutput(序列图片/格式化清单)
    参数（按 gifski 设计特性）：fps/quality/motion_quality/lossy_quality
          （数值）、width/height（输出尺寸限制）、fast_mode（ChoiceParam）、
          repeat/bounce/fixed_color(+启用)/matte(+启用)（Bool/Color/Int）、
          transparent_preview（BoolParam 勾选框，纯显示）
    组件：导出按钮 + 1:1 预览 + 透明背景显示
          （PanelSpec.export_enabled, preview_1to1, preview_bg_param）
    输入端口：帧率 / 宽度 / 高度（PortType.NUMBER，param=fps / out_width /
          out_height：连线值覆盖「帧速」/「指定宽度」/「指定高度」参数，断线恢复面板值）

    与「GIF 合成」(wand 共享调色板) /「GIF 合成(FFmpeg)」(palettegen 共享
    调色板) 为**平行路线**（ADR-0124）：gifski 每帧独立调色板（数千色/帧）
    + 时域仿色抗闪烁 + 有损 LZW——单帧质量最大，适合照片/渐变等复杂色板
    素材；共享调色板稳定可控（防帧间闪烁），适合录屏/UI。gifski 输出仍可
    接「GIF 优化」节点(gifsicle)再优化（业界标准串联）。
    """

    NODE_NAME = "GIF 合成（gifski）"

    # GIF 导出终端：实测尺寸 / 帧速 / 文件大小（ADR-0143）。
    METADATA_SPEC = GIF_EXPORT_META

    # 导出终端节点的框架契约（与 GIF 合成/GIF 优化节点一致）：
    # ui.py 按 EXPORT_KIND="gif" 分派导出，固定缓存 preview.gif。
    EXPORT_KIND = "gif"
    CACHE_FILENAME = "preview.gif"

    # 产物自身可播放 → 预览框播放真实产物（ADR-0144）
    PREVIEW_PRODUCT = True

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_export_gifski", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('导出', '编码', 'export', '质量'),
                icon=category_icon(NodeCategory.OUTPUT, "mdi6.file-gif-box"),
                inputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("帧率", PortType.NUMBER, show_name=True, param="fps"),
                    PortDefinition("宽度", PortType.NUMBER, show_name=True, param="out_width"),
                    PortDefinition("高度", PortType.NUMBER, show_name=True, param="out_height"),
                ),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    FloatParam("fps", "帧速", default=12.0, minimum=0.1, maximum=100),
                    IntParam("quality", "总体质量", default=100, minimum=1, maximum=100),
                    IntParam("motion_quality", "运动质量", default=100, minimum=1, maximum=100),
                    IntParam("lossy_quality", "有损质量", default=100, minimum=1, maximum=100),
                    IntParam("out_width", "指定宽度(px, 0=跟随输入)", default=0, minimum=0, maximum=10000, widget="spin"),
                    IntParam("out_height", "指定高度(px, 0=跟随输入)", default=0, minimum=0, maximum=10000, widget="spin"),
                    ChoiceParam("fast_mode", "速度档", options=GIFSKI_FAST_MODE),
                    IntParam("repeat", "循环次数(-1/0/N)", default=0, minimum=-1, maximum=10000, widget="spin"),
                    BoolParam("bounce", "往复", default=False),
                    BoolParam("fixed_color_enabled", "启用固定色", default=False),
                    ColorParam("fixed_color", "固定色(恒保留)", default="#000000"),
                    BoolParam("matte_enabled", "启用合成底色", default=False),
                    ColorParam("matte_color", "合成底色(半透明背景)", default="#ffffff"),
                    # 纯显示选项（与「GIF 合成」节点一致）：勾选后预览框改用
                    # 绿幕/品红色，便于观察透明通道，不触发运行。
                    BoolParam("transparent_preview", "透明预览", default=False),
                ),
                panel=PanelSpec(export_enabled=True, preview_1to1=True, preview_bg_param="transparent_preview"),
            ),
            help=(
                "输入图片序列\n"
                "用 gifski 合成 GIF（每帧独立调色板，单帧画质高，适合照片/渐变素材）：\n"
                "帧速：动画播放帧率（接入「帧率」数值端口时以连线值为准）\n"
                "总体质量/运动质量/有损质量：质量三轴（低值分别更粗糙/更多拖影/更多损失）\n"
                "指定宽度/高度：输出物宽高（0 = 不指定；接入「宽度」/「高度」数值端口时以连线值为准）\n"
                "速度档：编码速度档位\n"
                "循环次数：-1 = 不循环，0 = 无限，正数 = 重复 N 次\n"
                "往复：正放后接倒放\n"
                "固定色：调色板恒保留的颜色（勾选启用）\n"
                "合成底色：半透明像素合成的底色（勾选启用）\n"
                "透明输入按 GIF 透明语义保留（半透明像素二值化）\n"
                "可导出到本地文件；另输出格式化清单（生成的 GIF）"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输出类节点元数据契约：仅关键信息（节点自身定义展示）。

        execute 已把可读摘要（文件大小等）附到 MultiOutput.metadata，直接
        透出，不再逐端口展开/深度探测（与其它 GIF 导出节点一致）。
        """
        if isinstance(output, MultiOutput):
            return dict(output.metadata or {})
        return super().describe_output(output)

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        path = backend.export_gif_gifski(
            artifact, backend.workspace / cls.CACHE_FILENAME,
            fps=float(params["fps"]),
            quality=int(params["quality"]),
            motion_quality=int(params["motion_quality"]),
            lossy_quality=int(params["lossy_quality"]),
            width=int(params["out_width"]),
            height=int(params["out_height"]),
            fast_mode=GIFSKI_FAST_MODE.key_of(params["fast_mode"]),
            repeat=int(params["repeat"]),
            bounce=bool(params["bounce"]),
            fixed_color=params["fixed_color"] if params["fixed_color_enabled"] else None,
            matte=params["matte_color"] if params["matte_enabled"] else None,
        )
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(path),))
        return MultiOutput(
            {"格式化清单": manifest},
            metadata={**gif_export_summary(path), "文件大小": format_bytes(path.stat().st_size)},
        )




class GifOptimizeNode(StudioNode):
    """GIF 优化节点：gifsicle 后处理（GIF 文件级优化，见[关键 ADR-0078]）。

    处理：backend.optimize_gif → MultiOutput(格式化清单)
    参数：optimize/color_method/dither/colormap（ChoiceParam 下拉）、
          lossy/colors（IntParam 滑条+数值框）、recolor/careful（BoolParam 勾选框）、
          colormap_file（PaletteFileParam 文件选择行，仅 colormap=自定义文件 时启用）
    组件：导出按钮 + 1:1 预览（PanelSpec.export_enabled, preview_1to1）

    输入为 GIF 文件清单（GIF 合成节点的「格式化清单」输出端口），输出
    更新后的清单指向优化后的 GIF——wand 管像素质量（合成），gifsicle 管
    文件体积（-O3 帧优化 / --lossy 有损压缩 / GIF 级再降色 / 固定色板），
    职责互补，不破坏 wand 组装的共享调色板。
    """

    NODE_NAME = "GIF 优化（gifsicle）"

    # GIF 优化元数据恒为三项：优化前/后大小 + 压缩率（ADR-0142）。
    METADATA_SPEC = MetadataSpec((
        MetaField("优化前大小"), MetaField("优化后大小"), MetaField("压缩率"),
    ))

    # 导出终端节点的框架契约：与 GIF 合成节点一致——固定缓存 preview.gif，
    # 导出按钮把优化后的 GIF 复制到用户路径（ui.py 按 EXPORT_KIND 分派）。
    EXPORT_KIND = "gif"
    CACHE_FILENAME = "preview.gif"

    # 产物自身可播放 → 预览框播放真实产物（ADR-0144）
    PREVIEW_PRODUCT = True
    ico_center = 0.25
    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gif_optimize", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('压缩', '体积', '压缩率', 'lossy', 'optimize'),
                icon=qta.icon(  # 手动规定icon
                    "fa6s.square-full", "mdi6.file-gif-box", "fa6s.circle", "msc.sparkle-filled",
                    options=[
                        {"color": f"{NodeCategory.OUTPUT.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (self.ico_center, -self.ico_center), "scale_factor": 0.4, "color": f"{NodeCategory.OUTPUT.color}", },
                        {'offset': (self.ico_center, -self.ico_center), "scale_factor": 0.3, "color": "white", },
                    ],
                ),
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
                    BoolParam("careful", "兼容模式", default=False),
                ),
                panel=PanelSpec(export_enabled=True, preview_1to1=True),
            ),
            help=(
                "输入格式化清单（GIF 文件）\n"
                "用 gifsicle 做 GIF 文件级优化（体积优先）：\n"
                "优化级别：帧优化的强度档位\n"
                "有损度(0=关)：有损压缩程度（越大体积越小、伪影越多）\n"
                "GIF 级降色：勾选后启用 GIF 再降色与固定色板相关参数\n"
                "颜色数/取色方法/仿色/固定色板：GIF 级降色的参数（可配合色板文件）\n"
                "兼容模式：兼容老播放器的保守编码\n"
                "输出优化后的格式化清单，可导出到本地文件"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输出类节点元数据契约：仅关键信息（节点自身定义展示）。

        execute 已把可读摘要（优化前/后大小、压缩率）附到
        MultiOutput.metadata，直接透出，不再逐端口展开/深度探测；
        其余输出形状回落默认行为。
        """
        if isinstance(output, MultiOutput):
            return dict(output.metadata or {})
        return super().describe_output(output)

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




class PngExportNode(SequenceNode):
    """序列输出（原「格式化 PNG 输出」，ADR-0189 改名）：把上游序列写成 PNG 帧目录。

    处理：backend.export_pngs（写固定缓存 preview_frames/）
    参数：无
    组件：导出按钮 + 帧滑条（PanelSpec.export_enabled, scrub_frames）

    产物是帧目录（不可播放），逐帧查看由帧滑条承担（ADR-0144）：``execute`` 返回
    写入的文件元组，ui 侧把它当「帧路径列表」喂滑条（见 ``ui._frame_path_list``）。
    """

    NODE_NAME = "序列输出"

    # PNG 序列导出不覆写 describe_output：返回文件元组，元数据为两项（ADR-0142）。
    METADATA_SPEC = FILE_LIST_META

    # 导出终端节点的框架契约（与 GifExportNode 一致，ui.py 据此分派导出）。
    EXPORT_KIND = "png"                  # 导出类型（ui.export_node 按此分派）
    CACHE_FILENAME = "preview_frames"    # 运行写入本节点工作区的固定缓存目录

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "png_export", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('导出', '帧图片', 'export', '无损'),
                icon=category_icon(NodeCategory.OUTPUT, "mdi6.file-png-box"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                # 产物是帧目录（不可播放）→ 帧滑条逐帧查看（ADR-0144）。
                panel=PanelSpec(scrub_frames=True, export_enabled=True),
            ),
            help=(
                "输入图片序列\n"
                "把上游 RGBA PNG 帧输出到所选文件夹（「导出…」弹框保存）"
            ),
        )

    # 不覆写 describe_output：PNG 导出返回文件元组（非 MultiOutput），
    # 默认行为（default_describe_output 的文件元组分支）给出
    # 「输出文件数/输出总大小」可读摘要——输出类节点契约的唯一例外。

    @classmethod
    def execute(cls, inputs, params, backend):
        # 无路径参数：始终写入本节点工作区的固定缓存目录 preview_frames/，
        # 导出按钮把其中的帧复制到用户选择的目录（默认前缀 sequence_）。
        # 重新运行时先清空该固定缓存，避免残留上一轮的旧帧（导出会一并复制）。
        cache_dir = backend.workspace / cls.CACHE_FILENAME
        _remove_path(cache_dir)
        return backend.export_pngs(cls.sequence(inputs), cache_dir)



class WebpExportNode(SequenceNode):
    """WebP 动画导出：Pillow 内建动画 WebP 写入（零新依赖，见[关键 ADR-0101]）。

    处理：backend.export_webp → MultiOutput(序列图片)
    参数：fps/size_percent/quality（IntParam/FloatParam 数值）、
          lossless/transparent_preview（BoolParam 勾选框）
    输入端口：帧率 / %（PortType.NUMBER，param=fps / size_percent：连线值覆盖「帧速」/
          「尺寸 %」参数，断线恢复面板值）
    组件：导出按钮 + 1:1 预览（播放产物）+ 透明背景显示
          （PanelSpec.export_enabled, preview_1to1, preview_bg_param,
          PREVIEW_PRODUCT；动画 WebP 由 Qt 内置 qwebp 插件播放，ADR-0144）

    RGBA 逐帧无损保留 alpha；WebP 动画体积通常远小于 GIF。输出「格式化清单」
    端口（指向固定缓存 preview.webp 的成品文件清单，ADR-0187），可供分析节点、
    「输出到路径」/CLI 使用。
    """

    NODE_NAME = "WebP 动画导出"

    # 导出终端：基础字段「尺寸 / 文件大小」，透明序列无损时追加「编码」（ADR-0143）。
    METADATA_SPEC = EXPORT_FILE_META

    # 导出终端节点的框架契约（与其它输出节点一致）：
    # ui.py 按 EXPORT_KIND="webp" 分派导出，固定缓存 preview.webp。
    EXPORT_KIND = "webp"
    CACHE_FILENAME = "preview.webp"

    # 产物自身可播放 → 预览框播放真实产物（ADR-0144）
    PREVIEW_PRODUCT = True
    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "webp_export", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('动图', 'export', '透明'),
                icon=category_icon(NodeCategory.OUTPUT),
                inputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("帧率", PortType.NUMBER, show_name=True, param="fps"),
                    PortDefinition("%", PortType.NUMBER, show_name=True, param="size_percent"),
                ),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    FloatParam("fps", "帧速", default=12.0, minimum=0.1, maximum=100),
                    IntParam("size_percent", "尺寸 %", default=100, minimum=1, maximum=100),
                    IntParam("quality", "质量", default=80, minimum=0, maximum=100,
                             enabled_when=("lossless", (False,))),
                    BoolParam("lossless", "无损编码", default=False),
                    # 纯显示选项（与「GIF 合成」节点一致）：预览框绿幕/品红背景。
                    BoolParam("transparent_preview", "透明预览", default=False),
                ),
                panel=PanelSpec(export_enabled=True, preview_1to1=True, preview_bg_param="transparent_preview"),
            ),
            help=(
                "输入图片序列\n"
                "导出 WebP 动画（透明全保留，体积通常远小于 GIF）：\n"
                "帧速：动画播放帧率（接入「帧率」数值端口时以连线值为准）；"
                "尺寸 %：输出宽高比例（接入「%」数值端口时以连线值为准）\n"
                "质量：有损画质（0–100）\n"
                "无损编码：勾选后无损压缩（体积更大、画质无损）\n"
                "序列含透明时自动使用无损编码\n"
                "可导出到本地文件（「导出…」弹框）；输出图片序列（原样透传）"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输出类节点元数据契约：仅关键信息（节点自身定义展示）。

        execute 已把可读摘要（文件大小/编码模式）附到 MultiOutput.metadata，
        直接透出，不再逐端口展开/深度探测；其余输出形状回落默认行为。
        """
        if isinstance(output, MultiOutput):
            return dict(output.metadata or {})
        return super().describe_output(output)

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        cache = backend.workspace / cls.CACHE_FILENAME
        backend.export_webp(
            artifact, cache,
            fps=float(params["fps"]),
            quality=int(params["quality"]),
            lossless=bool(params["lossless"]),
            width_percent=int(params["size_percent"]),
        )
        # 输出「序列图片」透传端口（预览取首帧；WebP/APNG 无对应分析节点，
        # 不输出格式化清单端口）。输出类节点元数据契约：仅关键信息（可读
        # 文件大小）。序列含透明时后端强制无损（Pillow 有损路径丢 alpha），
        # 元数据如实报告编码模式。
        metadata: dict[str, Any] = {
            "尺寸": image_dimensions(cache),
            "文件大小": format_bytes(cache.stat().st_size),
        }
        if artifact.has_alpha and not bool(params["lossless"]):
            metadata["编码"] = "无损（序列含透明）"
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(cache),))
        return MultiOutput({"格式化清单": manifest}, metadata=metadata)



class ApngExportNode(SequenceNode):
    """APNG 动画导出：Pillow 内建 APNG 写入（零新依赖，见[关键 ADR-0101]）。

    处理：backend.export_apng → MultiOutput(序列图片)
    参数：fps（FloatParam 滑条+数值框）、size_percent（IntParam 滑条+数值框）、
          transparent_preview（BoolParam 勾选框，纯显示）
    输入端口：帧率 / %（PortType.NUMBER，param=fps / size_percent：连线值覆盖「帧速」/
          「尺寸 %」参数，断线恢复面板值）
    组件：导出按钮 + 1:1 预览（播放产物）+ 透明背景显示
          （PanelSpec.export_enabled, preview_1to1, preview_bg_param,
          PREVIEW_PRODUCT；Qt 不解 APNG 动画，走 Pillow 播放器，ADR-0144）

    无损格式（PNG 帧 + acTL 动画块），alpha 全保留。输出「格式化清单」端口
    （指向固定缓存 preview.apng 的成品文件清单，ADR-0187），固定缓存 preview.apng。
    """

    NODE_NAME = "APNG 导出"

    # 导出终端：实测尺寸 / 文件大小（ADR-0143）。
    METADATA_SPEC = EXPORT_FILE_META

    # 导出终端节点的框架契约：ui.py 按 EXPORT_KIND="apng" 分派导出。
    EXPORT_KIND = "apng"
    CACHE_FILENAME = "preview.apng"

    # 产物自身可播放 → 预览框播放真实产物（ADR-0144）
    PREVIEW_PRODUCT = True

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "apng_export", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('动图', 'export', '透明', '动画'),
                icon=category_icon(NodeCategory.OUTPUT),
                inputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("帧率", PortType.NUMBER, show_name=True, param="fps"),
                    PortDefinition("%", PortType.NUMBER, show_name=True, param="size_percent"),
                ),
                outputs=(PortDefinition("格式化清单", PortType.MANIFEST),),
                params=(
                    FloatParam("fps", "帧速", default=12.0, minimum=0.1, maximum=100),
                    IntParam("size_percent", "尺寸 %", default=100, minimum=1, maximum=100),
                    # 纯显示选项（与「WebP 动画导出」节点一致）：预览框绿幕/品红背景。
                    BoolParam("transparent_preview", "透明预览", default=False),
                ),
                panel=PanelSpec(export_enabled=True, preview_1to1=True, preview_bg_param="transparent_preview"),
            ),
            help=(
                "输入图片序列\n"
                "导出 APNG 动画（无损格式，alpha 全保留）：\n"
                "帧速：动画播放帧率（接入「帧率」数值端口时以连线值为准）；"
                "尺寸 %：输出宽高比例（接入「%」数值端口时以连线值为准）\n"
                "可导出到本地文件（「导出…」弹框）；输出图片序列（原样透传）"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        """输出类节点元数据契约：仅关键信息（节点自身定义展示）。

        execute 已把可读摘要（文件大小）附到 MultiOutput.metadata，直接
        透出，不再逐端口展开/深度探测；其余输出形状回落默认行为。
        """
        if isinstance(output, MultiOutput):
            return dict(output.metadata or {})
        return super().describe_output(output)

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        cache = backend.workspace / cls.CACHE_FILENAME
        backend.export_apng(
            artifact, cache,
            fps=float(params["fps"]),
            width_percent=int(params["size_percent"]),
        )
        # 输出「格式化清单」成品文件清单（ADR-0187）。
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(cache),))
        return MultiOutput(
            {"格式化清单": manifest},
            metadata={"尺寸": image_dimensions(cache), "文件大小": format_bytes(cache.stat().st_size)},
        )


# 单文件成品扩展名（「输出到路径」按目标扩展名判断输出形态，ADR-0189）。
_FINISHED_FILE_SUFFIXES = frozenset({".gif", ".webp", ".apng", ".ico"})


class PathExportNode(StudioNode):
    """输出到路径：按参数指定的路径写出产物（GUI 与 CLI 通用的终端输出节点）。

    处理：序列图片 → backend.export_pngs 写 frame_{index:06d}.png 帧目录；
          格式化清单（成品文件 gif/webp/apng/ico）→ 复制为单文件；
          多尺寸静态帧清单（ICO 合成 / ICO 输入）→ 目标 .ico 时 backend.write_ico 打包
    参数：output_path（OutputPathParam 路径行，默认空；扩展名决定形态：
          .gif / .webp / .apng / .ico 为单文件，其余按目录）
    组件：无预览（PanelSpec.no_preview；预览由上游合成节点承担、CLI 无预览需求，
          ADR-0192 / ADR-0144 豁免登记）

    输入端口「格式化清单」与「序列图片」二选一（同分析节点的双输入先例）；
    两个都接或都没接报清晰中文错误。输出目录不存在时自动新建；目录模式先
    清理旧的 frame_*.png，避免上一轮更多帧的残留混入。
    """

    NODE_NAME = "输出到路径"

    # 单文件与帧目录统一为「输出文件数 / 输出总大小」两项（FILE_LIST_META）。
    METADATA_SPEC = FILE_LIST_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "path_export", self.NODE_NAME, NodeCategory.OUTPUT,
                keywords=('导出', '保存', '目录', '批量', 'export', 'path'),
                icon=category_icon(NodeCategory.OUTPUT, "mdi6.export"),
                inputs=(
                    PortDefinition("格式化清单", PortType.MANIFEST),
                    PortDefinition("序列图片", PortType.SEQUENCE),
                ),
                params=(OutputPathParam("output_path", "输出路径", default=""),),
                panel=PanelSpec(no_preview=True),
            ),
            help=(
                "输入图片序列或格式化清单（二选一）\n"
                "把产物写到「输出路径」：\n"
                "序列图片：逐帧 PNG 写入目录（自动新建目录，先清旧帧）\n"
                "成品清单（GIF/WebP/APNG）：按同扩展名写出单文件\n"
                "ICO 尺寸清单：目标 .ico 时打包为 ICO 文件\n"
                "输出路径：.gif/.webp/.apng/.ico 结尾按单文件，其余按目录"
            ),
        )

    @classmethod
    def describe_output(cls, output):
        items = output if isinstance(output, (tuple, list)) else [output]
        files = [Path(item) for item in items if isinstance(item, (str, os.PathLike))]
        return {
            "输出文件数": len(files),
            "输出总大小": sum(path.stat().st_size for path in files if path.is_file()),
        }

    @classmethod
    def execute(cls, inputs, params, backend):
        raw = str(params.get("output_path") or "").strip()
        if not raw:
            raise ValueError("输出到路径：请填写输出路径")
        manifest = next((value for value in inputs if isinstance(value, MediaManifest)), None)
        sequence = next((value for value in inputs if isinstance(value, SequenceArtifact)), None)
        if manifest is not None and sequence is not None:
            raise ValueError("输出到路径：格式化清单与序列图片只能连接一个输入")
        target = Path(raw).expanduser()
        if sequence is not None:
            return cls._write_sequence(sequence, target, backend)
        if manifest is not None:
            return cls._write_manifest(manifest, target, backend)
        raise ValueError("输出到路径：缺少输入（请连接格式化清单或序列图片）")

    @classmethod
    def _write_sequence(cls, sequence: SequenceArtifact, target: Path, backend):
        if target.suffix.lower() in _FINISHED_FILE_SUFFIXES:
            raise ValueError(
                f"输出到路径：图片序列只能输出到目录（目标 {target.name} 是单文件扩展名）"
            )
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValueError(f"输出到路径：无法创建输出目录 {target}：{exc}") from exc
        for stale in target.glob("frame_*.png"):
            if stale.is_file():
                try:
                    stale.unlink()
                except OSError as exc:
                    raise ValueError(f"输出到路径：无法清理旧帧 {stale}：{exc}") from exc
        return backend.export_pngs(sequence, target, prefix="frame_")

    @classmethod
    def _write_manifest(cls, manifest: MediaManifest, target: Path, backend):
        target_suffix = target.suffix.lower()
        if target_suffix == ".ico" and manifest.kind is MediaKind.STATIC_SEQUENCE:
            # ICO 尺寸帧清单（各尺寸 PNG）→ 打包为 ICO 文件。
            return cls._write_ico(manifest, target, backend)
        suffix = manifest_format(manifest)
        if suffix not in ("gif", "webp", "apng", "ico"):
            raise ValueError(
                f"输出到路径：格式化清单源格式 .{suffix or '?'} 不支持单文件输出"
                "（需要 gif/webp/apng/ico 成品清单）"
            )
        if target_suffix != f".{suffix}":
            raise ValueError(
                f"输出到路径：目标扩展名 {target_suffix or '（空）'} 与清单源格式 .{suffix} 不匹配"
            )
        source = Path(manifest.sources[0])
        if not source.is_file():
            raise ValueError(f"输出到路径：清单源文件不存在（{source}）")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f"{target.name}.{uuid4().hex[:8]}.tmp")
            shutil.copy2(source, temp)
            os.replace(temp, target)
        except OSError as exc:
            raise ValueError(f"输出到路径：写入失败 {target}：{exc}") from exc
        return target

    @classmethod
    def _write_ico(cls, manifest: MediaManifest, target: Path, backend):
        artifact = SequenceArtifact(tuple(manifest.sources), 0, 0, True, "")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f"{target.name}.{uuid4().hex[:8]}.tmp")
            backend.write_ico(artifact, temp)
            os.replace(temp, target)
        except OSError as exc:
            raise ValueError(f"输出到路径：写入失败 {target}：{exc}") from exc
        return target
