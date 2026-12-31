"""通道处理节点：RGBA 通道分离/合并、A 通道提取/合并。"""

from __future__ import annotations
import qtawesome as qta
from ..core.domain import MultiOutput
from .definitions import (
    BoolParam,
    NodeCategory,
    NodeDefinition,
    PanelSpec,
    PortDefinition,
    PortType,
)
from .icon_resource import category_icon
from .metadata_spec import MetadataSpec, MetaField
from .parameter_panel import ParameterPanel
from .sequence_nodes import SequenceNode

class ChannelSplitNode(SequenceNode):
    """RGBA 通道分离：输入一个序列，输出红/绿/蓝/透明度四个序列（均为灰度图）。

    处理：backend.split_channels(clean_transparent, grayscale_output) → MultiOutput(R/G/B/A)
    参数：clean_transparent（BoolParam 勾选框「清理透明像素」，默认勾选：全透明
          像素的 R/G/B 记 0，不采用透明像素下隐藏的底色 RGB；取消 = 按原始通道值拆）；
          grayscale_output（BoolParam 勾选框「灰度输出」，默认勾选：四路均为灰度图；
          取消 = 纯色通道图 R→(v,0,0)/G→(0,v,0)/B→(0,0,v)，A 恒灰度，ADR-0201）
    组件：帧滑条（PanelSpec.scrub_frames）
    """

    NODE_NAME = "RGBA 通道分离"

    # 多输出：默认摘要按端口名逐通道展开，故基础字段 = 4 端口 × (帧数/尺寸)（ADR-0142）。
    METADATA_SPEC = MetadataSpec((
        MetaField("R 帧数"), MetaField("R 尺寸"),
        MetaField("G 帧数"), MetaField("G 尺寸"),
        MetaField("B 帧数"), MetaField("B 尺寸"),
        MetaField("A 帧数"), MetaField("A 尺寸"),
    ))

    ico_center = -0.15
    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "channel_split", self.NODE_NAME, NodeCategory.CHANNEL,
                keywords=('拆分', '分通道', 'split', '拆开'),
                # icon=category_icon(NodeCategory.CHANNEL),
                icon=qta.icon(  # 手动规定icon 手动icon
                    "fa6s.square-full", "mdi.call-split","mdi.square", "mdi.square", "mdi.square",
                    rotated=90,
                    options=[
                        {"color": f"{NodeCategory.CHANNEL.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (0.3, self.ico_center+0.15), "color": "#FF0000", "scale_factor": 0.2},
                        {'offset': (0.3, self.ico_center), "color": "#00FF00", "scale_factor": 0.2},
                        {'offset': (0.3, self.ico_center-0.15), "color": "#0000FF", "scale_factor": 0.2},

                    ],
                ),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(
                    PortDefinition("R", PortType.SEQUENCE, show_name=True),
                    PortDefinition("G", PortType.SEQUENCE, show_name=True),
                    PortDefinition("B", PortType.SEQUENCE, show_name=True),
                    PortDefinition("A", PortType.SEQUENCE, show_name=True),
                ),
                panel=PanelSpec(scrub_frames=True),
                params=(
                    # 透明像素清理（ADR-0197）：全透明像素的隐藏 RGB 不计入 R/G/B。
                    # 默认勾选——透明画布残留的底色（如绿幕 #00ff00）会让对应通道整幅顶满。
                    BoolParam("clean_transparent", "清理透明像素", default=True),
                    # 灰度输出（ADR-0201）：默认勾选=四路灰度图；取消=纯色通道图（方案 A）。
                    BoolParam("grayscale_output", "灰度输出", default=True),
                ),
            ),
            help=(
                "输入图片序列\n"
                "把每帧的 R/G/B/A 四个通道拆成四个序列（灰度值 = 通道值）\n"
                "清理透明像素（默认勾选）：全透明像素的 R/G/B 记 0，不采用透明像素下隐藏的底色 RGB；"
                "取消勾选则按原始通道值拆（含隐藏 RGB）\n"
                "灰度输出（默认勾选）：四路输出灰度图；取消勾选则 R/G/B 输出纯色通道图"
                "（红→(v,0,0)、绿→(0,v,0)、蓝→(0,0,v)，透明度通道仍灰度），便于直观查看\n"
                "输出四个图片序列（R、G、B、A）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        red, green, blue, alpha = backend.split_channels(
            cls.sequence(inputs),
            clean_transparent=bool(params.get("clean_transparent", True)),
            grayscale_output=bool(params.get("grayscale_output", True)),
        )
        return MultiOutput({
            "R": red,
            "G": green,
            "B": blue,
            "A": alpha,
        })




class ChannelMergeNode(SequenceNode):
    """RGBA 通道合并：红/绿/蓝/透明度四路序列 → 一个 RGBA 序列（与通道分离互逆）。

    处理：backend.merge_channels(red, green, blue, alpha, grayscale_input)
    参数：grayscale_input（BoolParam 勾选框「灰度输入」，默认勾选：各输入取灰度值
          convert("L")；取消 = 红/绿/蓝输入各取自身颜色平面 R/G/B，透明度通道仍按
          灰度，与「灰度输出」取消勾选的纯色通道图配对，ADR-0201）
    组件：帧滑条（PanelSpec.scrub_frames）
    """

    NODE_NAME = "RGBA 通道合并"
    ico_center = -0.15
    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "channel_merge", self.NODE_NAME, NodeCategory.CHANNEL,
                keywords=('拼合', '组装', 'merge'),
                icon=qta.icon(  # 手动规定icon
                    "fa6s.square-full", "mdi.call-merge", "mdi.square", "mdi.square", "mdi.square",
                    rotated=90,
                    options=[
                        {"color": f"{NodeCategory.CHANNEL.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (0.3, self.ico_center + 0.15), "color": "#FF0000", "scale_factor": 0.2},
                        {'offset': (0.3, self.ico_center), "color": "#00FF00", "scale_factor": 0.2},
                        {'offset': (0.3, self.ico_center - 0.15), "color": "#0000FF", "scale_factor": 0.2},
                    ],
                ),
                inputs=(
                    PortDefinition("R", PortType.SEQUENCE, show_name=True),
                    PortDefinition("G", PortType.SEQUENCE, show_name=True),
                    PortDefinition("B", PortType.SEQUENCE, show_name=True),
                    PortDefinition("A", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 灰度输入（ADR-0201）：默认勾选=各输入取灰度值（convert L）；
                    # 取消=红/绿/蓝输入各取自身颜色平面（配「灰度输出」取消的纯色通道图）。
                    BoolParam("grayscale_input", "灰度输入", default=True),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入 R/G/B/A 四路序列\n"
                "把各通道值合成一个 RGBA 序列（未连接的透明度通道按不透明处理）\n"
                "灰度输入（默认勾选）：各输入取灰度值作为通道值（配灰度通道图）；"
                "取消勾选则红/绿/蓝输入各取自身颜色平面（配纯色通道图，两节点开关需同开同关）\n"
                "各通道序列长度必须一致\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        # 输入按端口定义顺序占位（未连接为 None）：红/绿/蓝/透明度。
        red, green, blue, alpha = (inputs + [None] * 4)[:4]
        return backend.merge_channels(
            red, green, blue, alpha,
            grayscale_input=bool(params.get("grayscale_input", True)),
        )




class AlphaSplitNode(SequenceNode):
    """A 通道提取：输入 RGBA 序列 → 输出 alpha 通道灰度序列（只物化 1 份缓存）。

    处理：backend.split_alpha
    参数：无
    组件：帧滑条（PanelSpec.scrub_frames）

    与「RGBA 通道分离」的透明度通道语义一致，但不额外物化红/绿/蓝三份
    通道缓存——只想提取 alpha 时无需为 RGBA 分离的 4 份缓存付账。
    """

    NODE_NAME = "A 通道提取"
    ico_center = -0.15
    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "alpha_split", self.NODE_NAME, NodeCategory.CHANNEL,
                keywords=('alpha', '透明', 'split', '蒙版'),
                icon=qta.icon(  # 手动规定icon
                    "fa6s.square-full", "mdi.call-split", "mdi.square", "mdi.square-outline",
                    rotated=90,
                    options=[
                        {"color": f"{NodeCategory.CHANNEL.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (0.3, self.ico_center), "color": "white", "scale_factor": 0.2},
                        {'offset': (0.3, self.ico_center - 0.15), "color": "white", "scale_factor": 0.2},
                    ],
                ),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("透明度通道", PortType.SEQUENCE),),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "提取透明度（alpha）通道为灰度序列\n"
                "输出透明度通道序列（灰度值 = 原 alpha）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.split_alpha(cls.sequence(inputs))




class AlphaMergeNode(SequenceNode):
    """A 通道合并：RGB 序列 + alpha 灰度序列 → RGBA 序列（与 A 通道分离 互逆）。

    处理：backend.merge_alpha(rgb, alpha)
    参数：无
    组件：帧滑条（PanelSpec.scrub_frames）
    """

    NODE_NAME = "A 通道合并"
    ico_center = -0.15
    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "alpha_merge", self.NODE_NAME, NodeCategory.CHANNEL,
                keywords=('alpha', '透明', 'merge', '蒙版'),
                icon=qta.icon(  # 手动规定icon
                    "fa6s.square-full", "mdi.call-merge", "mdi.square", "mdi.square-outline",
                    rotated=90,
                    options=[
                        {"color": f"{NodeCategory.CHANNEL.color}"},
                        {"color": "white", "scale_factor": 0.8},
                        {'offset': (0.3, self.ico_center), "color": "white", "scale_factor": 0.2},
                        {'offset': (0.3, self.ico_center-0.15), "color": "white", "scale_factor": 0.2},
                    ],
                ),
                inputs=(
                    PortDefinition("RGB序列", PortType.SEQUENCE, show_name=True),
                    PortDefinition("透明度通道", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入 RGB 序列与透明度通道（灰度序列）\n"
                "把彩色通道与透明度灰度值合成 RGBA 序列（透明度通道未连接按不透明处理）\n"
                "长度/帧尺寸须一致\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        # 输入按端口定义顺序占位（未连接为 None）：RGB序列/透明度通道。
        rgb, alpha = (inputs + [None] * 2)[:2]
        return backend.merge_alpha(rgb, alpha)
