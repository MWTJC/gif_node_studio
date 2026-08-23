"""输出/导出节点：ico 合成、GIF 合成/优化、PNG 序列导出（EXPORT_KIND 分派）。"""

from __future__ import annotations

from typing import Any

from ..core.domain import MediaKind, MediaManifest, MultiOutput
from ..core.options import GIFSICLE_COLORMAP, GIFSICLE_COLOR_METHOD, GIFSICLE_DITHER, GIFSICLE_OPTIMIZE
from ..media.backend import _remove_path
from ..media.media_info import format_bytes
from .definitions import (
    BoolParam,
    ChoiceParam,
    FloatParam,
    IntParam,
    NodeCategory,
    NodeDefinition,
    PaletteFileParam,
    PortDefinition,
    PortType,
)
from .node_base import StudioNode
from .parameter_panel import ParameterPanel
from .sequence_nodes import SequenceNode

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
                    PortDefinition(f"{res}", PortType.SEQUENCE, show_name=True)
                    for res in [256, 128, 64, 48, 32, 24, 16]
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
        _remove_path(cache_dir)
        return backend.export_pngs(cls.sequence(inputs), cache_dir)
