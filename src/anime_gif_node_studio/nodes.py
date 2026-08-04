from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from typing import Any


class PortType(str, Enum):
    MANIFEST = "manifest"
    SEQUENCE = "sequence"


class NodeCategory(str, Enum):
    INPUT = "输入"
    PREFORMAT = "预格式化"
    FORMAT = "格式化"
    PROCESS = "一般处理"
    OUTPUT = "输出"


CATEGORY_COLORS = {
    NodeCategory.INPUT: (48, 105, 152),
    NodeCategory.PREFORMAT: (115, 78, 145),
    NodeCategory.FORMAT: (35, 130, 112),
    NodeCategory.PROCESS: (176, 103, 43),
    NodeCategory.OUTPUT: (145, 58, 67),
}
PORT_COLORS = {PortType.MANIFEST: (104, 184, 255), PortType.SEQUENCE: (255, 184, 77)}


@dataclass(frozen=True)
class PortDefinition:
    name: str
    type: PortType


@dataclass(frozen=True)
class ParamDefinition:
    name: str
    label: str
    kind: str
    default: Any
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class NodeDefinition:
    kind: str
    title: str
    category: NodeCategory
    inputs: tuple[PortDefinition, ...] = ()
    outputs: tuple[PortDefinition, ...] = ()
    params: tuple[ParamDefinition, ...] = ()

    def default_params(self) -> dict[str, Any]:
        return {parameter.name: deepcopy(parameter.default) for parameter in self.params}


M = PortDefinition("格式化清单", PortType.MANIFEST)
S = PortDefinition("序列图片", PortType.SEQUENCE)
P = ParamDefinition
NODE_DEFINITIONS = (
    NodeDefinition("video_input", "视频输入", NodeCategory.INPUT, outputs=(M,), params=(P("path", "视频文件", "video", ""),)),
    NodeDefinition("image_sequence_input", "静态图片序列输入", NodeCategory.INPUT, outputs=(M,), params=(P("path", "序列首图", "image", ""),)),
    NodeDefinition("gif_input", "gif输入", NodeCategory.INPUT, outputs=(M,), params=(P("path", "GIF 文件", "gif", ""),)),
    NodeDefinition("trim", "时间 / 帧位截取", NodeCategory.PREFORMAT, inputs=(M,), outputs=(M,), params=(P("range_mode", "范围单位", "choice", "time", choices=("time", "frame")), P("start", "开始", "float", 0.0, 0), P("end", "结束（0=末尾）", "float", 0.0, 0), P("sample_fps", "采样帧率", "float", 12.0, 0.1, 120))),
    NodeDefinition("crop", "画面裁剪", NodeCategory.PREFORMAT, inputs=(M,), outputs=(M,), params=(P("left", "左 %", "float", 0.0, 0, 99), P("top", "上 %", "float", 0.0, 0, 99), P("right", "右 %", "float", 100.0, 1, 100), P("bottom", "下 %", "float", 100.0, 1, 100))),
    NodeDefinition("format", "格式化", NodeCategory.FORMAT, inputs=(M,), outputs=(S,), params=(P("scale_percent", "解码分辨率 %", "int", 100, 1, 100),)),
    NodeDefinition("brightness", "亮度调整", NodeCategory.PROCESS, inputs=(S,), outputs=(S,), params=(P("amount", "亮度", "float", 0.0, -100, 100),)),
    NodeDefinition("saturation", "饱和度调整", NodeCategory.PROCESS, inputs=(S,), outputs=(S,), params=(P("amount", "饱和度", "float", 0.0, -100, 200),)),
    NodeDefinition("hue", "色相调整", NodeCategory.PROCESS, inputs=(S,), outputs=(S,), params=(P("amount", "色相", "float", 0.0, -180, 180),)),
    NodeDefinition("color_balance", "色彩平衡调整", NodeCategory.PROCESS, inputs=(S,), outputs=(S,), params=(P("red", "红", "float", 0.0, -100, 100), P("green", "绿", "float", 0.0, -100, 100), P("blue", "蓝", "float", 0.0, -100, 100))),
    NodeDefinition("ping_pong", "序列往复", NodeCategory.PROCESS, inputs=(S,), outputs=(S,)),
    NodeDefinition("gif_export", "GIF 合成", NodeCategory.OUTPUT, inputs=(S,), params=(P("path", "输出 GIF", "save_gif", ""), P("fps", "帧速", "float", 12.0, 0.1, 100), P("size_percent", "尺寸 %", "int", 100, 1, 100), P("colors", "颜色数", "int", 256, 2, 256), P("dither", "半调", "choice", "FloydSteinberg", choices=("FloydSteinberg", "Riemersma", "None")), P("optimize", "帧/透明优化", "bool", True))),
    NodeDefinition("png_export", "格式化 PNG 输出", NodeCategory.OUTPUT, inputs=(S,), params=(P("path", "输出文件夹", "directory", ""),)),
)
DEFINITIONS_BY_KIND = {definition.kind: definition for definition in NODE_DEFINITIONS}
