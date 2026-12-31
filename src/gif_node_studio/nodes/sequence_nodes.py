"""序列处理节点：序列族基类 SequenceNode + 序列处理分类节点。"""

from __future__ import annotations

from typing import Any

from ..core.domain import MultiOutput, SequenceArtifact
from ..core.options import (
    BLEND_MODE,
    EDGE_SMOOTH_ALGORITHM,
    FREEZE_END,
    HALFTONE_ANGLE,
    HALFTONE_SHAPE,
    LENGTH_ALIGN_METHOD,
    MEDIAN_FILTER_ALGORITHM,
    MEDIAN_SIZE,
    MORPH_MODE,
    MORPH_SHAPE,
    PIXEL_UPSCALE_FACTOR,
    PIXEL_UPSCALE_FILTER,
    RESAMPLE,
    SCALE_STRATEGY,
    STATIC_HOLD_REFERENCE,
)
from .definitions import (
    ChoiceParam,
    FloatParam,
    IntParam,
    NodeCategory,
    NodeDefinition,
    OverlayPositionParam,
    PanelSpec,
    PortDefinition,
    PortType,
    RazorCutParam,
    TrimRangeParam,
)
from .icon_resource import category_icon
from .metadata_spec import SEQUENCE_META, MetadataSpec, MetaField
from .node_base import StudioNode
from .overlay_position import make_overlay_position_panel
from .parameter_panel import ParameterPanel
from .razor_strip import make_razor_panel
from .trim_strip import make_trim_panel

class SequenceNode(StudioNode):
    """序列族基类：只拥有共享的输入校验与输出元数据基础字段声明。"""

    # 序列产物元数据恒为「帧数 / 尺寸 / 包含透明通道」（ADR-0142）。
    METADATA_SPEC = SEQUENCE_META

    @classmethod
    def sequence(cls, inputs: list[Any]) -> SequenceArtifact:
        return cls.require_input(inputs)




class PingPongNode(SequenceNode):
    """序列倒带。

    处理：backend.rewind_sequence
    参数：无
    组件：帧滑条（PanelSpec.scrub_frames）
    """

    NODE_NAME = "序列倒带"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "ping_pong", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('倒放', '往复', '反放', 'reverse', '回文'),
                icon=category_icon(NodeCategory.SEQUENCE, "ri.arrow-left-right-line"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "把序列倒序输出（倒带，只输出反转结果，不自动接回原序列）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.rewind_sequence(cls.sequence(inputs))




class SequenceAddNode(SequenceNode):
    """序列相加：输入主序列A/追加序列B，以 A 分辨率为基准缩放 B 后追加到 A 末尾。

    处理：backend.concat_sequences(a, b, resample, strategy)
    参数：resample/strategy（ChoiceParam 下拉）
    组件：帧滑条（PanelSpec.scrub_frames）

    端口位约定：第一端口 = 主序列 A（不显示端口名，A 的全部帧原样保留在
    输出开头）；第二端口 = 「追加物」（被缩放后追加到 A 末尾的 B）。
    """

    NODE_NAME = "序列相加"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sequence_add", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('拼接', '追加', '合并', 'concat', 'append', '连接'),
                icon=category_icon(NodeCategory.SEQUENCE,"ri.file-add-fill"),
                inputs=(
                    PortDefinition("序列A", PortType.SEQUENCE, show_name=False),
                    PortDefinition("追加物", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.RESAMPLE / options.SCALE_STRATEGY
                    # （标签/默认值/机器键派生，修改选项只改 options.py 一处）。
                    ChoiceParam("resample", "缩放算法", options=RESAMPLE),
                    ChoiceParam("strategy", "缩放策略", options=SCALE_STRATEGY),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列（主序列）与追加物（要接在后面的序列）\n"
                "以主序列分辨率为基准，把追加物缩放后接到主序列末尾：\n"
                "缩放算法：放大/缩小时的画面重采样方式\n"
                "缩放策略：追加画面不满画布/超出画布时的摆放方式\n"
                "输出图片序列（= 主序列全部帧 + 缩放后的追加物帧）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        if len(inputs) < 2 or inputs[0] is None or inputs[1] is None:
            raise ValueError("序列相加需要连接两个输入序列（主序列在上、追加物在下）")
        # inputs[0] = 主序列 A，inputs[1] = 追加物 B。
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




class SequenceOverlayNode(SequenceNode):
    """序列叠加：输入基础序列A/叠加序列B，把 B 层叠到 A 上（平面叠加，逐帧合成）。

    处理：backend.overlay_sequences(a, b, resample, strategy, blend, offset_x, offset_y)
    参数：resample/strategy/blend（ChoiceParam 下拉）+ offset_x/offset_y（中心偏移 %，
          ±100 默认 0，被 OverlayPositionParam 接管：可视化定位画布拖拽 + 数值输入框
          双向同步，ADR-0198 / ADR-0200）
    组件：可视化定位（OverlayPositionParam 接管，画布占预览区，参数逐帧同构锚定
          首帧；无帧滑条——ADR-0144 豁免②，与画面裁剪同款）

    端口位约定：第一端口 = 基础序列 A（不显示端口名，决定画布/输出长度）；
    第二端口 = 「叠加物」（层叠到 A 上的 B）。
    """

    NODE_NAME = "序列叠加"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sequence_overlay", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('合成', '覆盖', '图层', 'overlay', '混合'),
                icon=category_icon(NodeCategory.SEQUENCE,"mdi.layers-plus"),
                inputs=(
                    PortDefinition("序列A", PortType.SEQUENCE, show_name=False),
                    PortDefinition("叠加物", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 与「序列相加」完全一致的缩放选项（单一源头 options.py）。
                    ChoiceParam("resample", "缩放算法", options=RESAMPLE),
                    ChoiceParam("strategy", "缩放策略", options=SCALE_STRATEGY),
                    # 混合模式（ADR-0181）；默认「正常（覆盖）」= 旧行为。
                    ChoiceParam("blend", "混合模式", options=BLEND_MODE),
                    # 中心偏移（ADR-0198）：叠加物中心相对画布中心的位移，按画布
                    # 宽/高百分比计（正 X 右、正 Y 下）；被 OverlayPositionParam 接管
                    # 拖拽，editable_owned=True（ADR-0200）→ 同时保留数值输入框。
                    FloatParam("offset_x", "中心偏移 X %", default=0.0, minimum=-100, maximum=100, widget="spin", decimals=2),
                    FloatParam("offset_y", "中心偏移 Y %", default=0.0, minimum=-100, maximum=100, widget="spin", decimals=2),
                    OverlayPositionParam(
                        "position", "可视化定位",
                        owned=("offset_x", "offset_y"),
                        linked=("strategy",),
                        data_source="overlay_frames",
                        widget_factory=make_overlay_position_panel,
                        editable_owned=True,
                    ),
                ),
                panel=PanelSpec(),
            ),
            help=(
                "输入图片序列（基础，画布/底层）与叠加物（要叠在上面的序列）\n"
                "把叠加物逐帧层叠到基础序列上（基础序列决定输出长度与画布）：\n"
                "叠加物帧数不足时循环重复，多于输出长度时取前面部分\n"
                "缩放算法：放大/缩小时的画面重采样方式\n"
                "缩放策略：叠加画面不满画布/超出画布时的摆放方式\n"
                "混合模式：两层怎么混（正常=直接覆盖；其余为正片叠底/滤色/叠加等混合公式）\n"
                "中心偏移 X/Y %：叠加物中心相对画布中心的偏移（按画布宽/高百分比，正 X 右、正 Y 下）；"
                "也可在「可视化定位」画布里直接拖动叠加物\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        if len(inputs) < 2 or inputs[0] is None or inputs[1] is None:
            raise ValueError("序列叠加需要连接两个输入序列（基础序列在上、叠加物在下）")
        # inputs[0] = 基础序列 A，inputs[1] = 叠加物 B。
        a, b = inputs[0], inputs[1]
        if not isinstance(a, SequenceArtifact) or not isinstance(b, SequenceArtifact):
            raise ValueError("序列叠加的两个输入都必须是图片序列")
        return backend.overlay_sequences(
            a,
            b,
            resample=RESAMPLE.key_of(params["resample"]),
            strategy=SCALE_STRATEGY.key_of(params["strategy"]),
            blend=BLEND_MODE.key_of(params["blend"]),
            offset_x=float(params.get("offset_x", 0.0)),
            offset_y=float(params.get("offset_y", 0.0)),
        )



class SequenceTrimNode(SequenceNode):
    """序列截取：输入序列 → 输出序列，胶片条上拖动起止手柄仅输出区间 [start, end)。

    处理：backend.trim_sequence(start, end)
    参数：start/end（IntParam spin 数值框，被 TrimRangeParam 接管不生成常规行）
    组件：区间截取胶片条（TrimStripPanel 双手柄接管，PR 时间轴式）

    从「起始/结束帧两个数值框」升级为「胶片条双手柄拖拽」（ADR-0115，与
    序列剃刀同构）：蓝色起始手柄/橙色结束手柄标记区间，区间内部高亮、外部
    压暗，拖拽实时预览区间首尾帧（起始帧 / 结束帧，不依赖运行）；``start``/
    ``end`` 仍为 0 基切片下标、参数名/值域与旧版一致——旧存档读取透明。
    """

    NODE_NAME = "序列截取"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sequence_trim", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('裁剪', '区间', 'trim', '片段', '截断'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.view-column"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 值仍由常规 IntParam 声明承载（默认值/存档兼容不变）；
                    # 面板中被 TrimRangeParam 接管，不生成数值行（与裁剪的
                    # left/top/right/bottom 同款「纯声明 + 常规参数」模式）。
                    IntParam("start", "起始帧", default=0, minimum=0, maximum=1000000, widget="spin"),
                    IntParam("end", "结束帧", default=1, minimum=5, maximum=1000000, widget="spin"),
                    # 接管型参数（ADR-0109/ADR-0115）：面板用双手柄胶片条
                    # （TrimStripPanel）接管 start/end 参数行，值由拖拽直接
                    # 读写，不再生成数值滑条。
                    TrimRangeParam(
                        "trim_range", "区间截取",
                        owned=("start", "end"),
                        data_source="sequence_frames",
                        widget_factory=make_trim_panel,
                    ),
                ),
                panel=PanelSpec(),
            ),
            help=(
                "输入图片序列\n"
                "在胶片条上拖动蓝色起始/橙色结束手柄，只保留区间内的帧：\n"
                "区间 [起始帧, 结束帧)（结束帧不包含），两端手柄均可拖到序列边界\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        return backend.trim_sequence(
            artifact,
            start=int(params["start"]),
            end=int(params["end"]),
        )



class SequenceRazorNode(SequenceNode):
    """序列剃刀（序列 → 两个序列）：PR 剃刀工具式切割。

    处理：backend.split_sequence(cut) → MultiOutput(段A/段B)
    参数：cut（RazorCutParam 接管型参数）
    组件：胶片条剃刀接管控件（RazorStripPanel，data_source=sequence_frames）

    输入一个序列，在鼠标拖动的红色剃刀线（``RazorStripWidget`` 胶片条）处
    切成两段：段A = frames[:cut]、段B = frames[cut:]（``cut`` 为 0 基切片
    下标，即第 cut 帧与第 cut+1 帧之间）。切割位置由节点参数 ``cut`` 承载
    （面板侧由剃刀条接管，不生成数值滑条行）；执行按 ``MultiOutput`` 端口名
    输出两个序列，供下游分别连线（与 RGBA 通道分离同款多输出端口解析）。
    """

    NODE_NAME = "序列剃刀"

    # 多输出：默认摘要按端口名逐通道展开，故基础字段 = 段A/段B × (帧数/尺寸)（ADR-0142）。
    METADATA_SPEC = MetadataSpec((
        MetaField("段A 帧数"), MetaField("段A 尺寸"),
        MetaField("段B 帧数"), MetaField("段B 尺寸"),
    ))

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sequence_razor", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('切割', '切分', '分两段', 'split', 'razor'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi6.razor-double-edge"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(
                    PortDefinition("段A", PortType.SEQUENCE, show_name=True),
                    PortDefinition("段B", PortType.SEQUENCE, show_name=True),
                ),
                params=(
                    # 接管型参数（ADR-0109）：面板用胶片条（RazorStripPanel）
                    # 接管 cut 参数行，值由拖拽直接读写，不再生成数值滑条。
                    RazorCutParam(
                        "cut", "切割帧",
                        default=1, minimum=1, maximum=1000000,
                        owned=("cut",),
                        data_source="sequence_frames",
                        widget_factory=make_razor_panel,
                    ),
                ),
            ),
            help=(
                "输入图片序列\n"
                "拖动红色剃刀线，把序列切成两段：\n"
                "切割位置 = 剃刀线所在帧边界，段A 与段B 两端都非空\n"
                "输出两个图片序列（段A、段B）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        a, b = backend.split_sequence(artifact, int(params["cut"]))
        return MultiOutput({"段A": a, "段B": b})




class ResolutionAlignNode(SequenceNode):
    """分辨率统一：输入序列A/序列B，以 A 分辨率为基准把 B 缩放到 A 尺寸（供通道合并前对齐）。

    处理：backend.align_resolution(a, b, resample, strategy)
    参数：resample/strategy（ChoiceParam 下拉）
    组件：帧滑条（PanelSpec.scrub_frames）

    端口位约定：第一端口 = 待处理序列 B（不显示端口名，与其他节点单输入直觉
    一致）；第二端口 = 「分辨率源」（决定目标分辨率的 A）。
    """

    NODE_NAME = "分辨率统一"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "resolution_align", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('对齐', '尺寸', 'align', 'resize'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.move-resize-variant"),
                inputs=(
                    PortDefinition("序列B", PortType.SEQUENCE, show_name=False),
                    PortDefinition("分辨率源", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 与「序列相加」完全一致的缩放选项（单一源头 options.py）。
                    ChoiceParam("resample", "缩放算法", options=RESAMPLE),
                    ChoiceParam("strategy", "缩放策略", options=SCALE_STRATEGY),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列（待处理，被缩放）与分辨率源（决定目标分辨率的序列）\n"
                "以分辨率源序列的尺寸为目标，把待处理序列逐帧缩放对齐：\n"
                "缩放算法：放大/缩小时的画面重采样方式\n"
                "缩放策略：画面不满画布/超出画布时的摆放方式\n"
                "输出处理后的图片序列（帧数不变，尺寸 = 分辨率源的尺寸）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        if len(inputs) < 2 or inputs[0] is None or inputs[1] is None:
            raise ValueError("分辨率统一需要连接两个输入序列（待处理序列在上、分辨率源在下）")
        # inputs[0] = 待处理序列 B，inputs[1] = 分辨率源 A。
        b, a = inputs[0], inputs[1]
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
    """序列长度统一：输入序列A/序列B，按 A 的长度统一 B 的帧数（延长方式可选）。

    处理：backend.align_length(a, b, method)
    参数：method（ChoiceParam 下拉）
    组件：帧滑条（PanelSpec.scrub_frames）

    端口位约定：第一端口 = 待处理序列 B（不显示端口名）；第二端口 =
    「长度源」（决定目标长度的 A）。
    """

    NODE_NAME = "序列长度统一"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "length_align", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('对齐', '帧数', 'align', '补帧', '循环'),
                icon=category_icon(NodeCategory.SEQUENCE, "fa6s.diagram-next"),
                inputs=(
                    PortDefinition("序列B", PortType.SEQUENCE, show_name=False),
                    PortDefinition("长度源", PortType.SEQUENCE, show_name=True),
                ),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(ChoiceParam("method", "方式", options=LENGTH_ALIGN_METHOD),),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列（待处理，被统一长度）与长度源（决定目标长度的序列）\n"
                "按长度源序列的长度统一待处理序列：短了补帧、长了截断，分辨率不变\n"
                "方式：补帧时的延长策略（不足长度时的重复/采样方式）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        if len(inputs) < 2 or inputs[0] is None or inputs[1] is None:
            raise ValueError("序列长度统一需要连接两个输入序列（待处理序列在上、长度源在下）")
        # inputs[0] = 待处理序列 B，inputs[1] = 长度源 A。
        b, a = inputs[0], inputs[1]
        if not isinstance(a, SequenceArtifact) or not isinstance(b, SequenceArtifact):
            raise ValueError("序列长度统一的两个输入都必须是图片序列")
        return backend.align_length(
            a,
            b,
            method=LENGTH_ALIGN_METHOD.key_of(params["method"]),
        )




class EdgeSmoothNode(SequenceNode):
    """保边平滑：去噪的同时不糊边（源侧振铃白边/软边清理）。

    处理：backend.edge_smooth_sequence(radius=..., algorithm=...)
    参数：radius（IntParam 滑条+数值框，1..6，默认 2）、algorithm（ChoiceParam 下拉）
    组件：帧滑条（PanelSpec.scrub_frames）

    面向「录屏转出的 GIF」：源侧振铃白边/编码软边在颜色域调参救不回来，
    必须先做空间域清理。实测 Kuwahara（默认）是唯一「去噪 + 边缘变锐」双赢的
    算子；双边滤波在本类素材上去噪弱且成倍增加唯一色数（见 ADR-0136）。
    """

    NODE_NAME = "保边平滑"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "edge_smooth", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('模糊', '降噪', '去噪', '双边', '磨皮', 'kuwahara', 'bilateral'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.blur"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.EDGE_SMOOTH_ALGORITHM
                    ChoiceParam("algorithm", "算法", options=EDGE_SMOOTH_ALGORITHM),
                    IntParam("radius", "半径", default=2, minimum=1, maximum=6),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "清理录屏/转码带来的杂色与白边，同时不把边缘糊掉（建议放在量化之前）：\n"
                "算法：保边平滑方式（去噪与保边的取舍）\n"
                "半径：越大清理越强（1–6，默认 2）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.edge_smooth_sequence(
            cls.sequence(inputs),
            radius=int(params["radius"]),
            algorithm=EDGE_SMOOTH_ALGORITHM.key_of(params["algorithm"]),
        )




class MedianFilterNode(SequenceNode):
    """中值去斑：用邻域中值替换像素，抹掉孤立杂点/抖动斑点。

    处理：backend.median_filter_sequence(size=..., algorithm=...)
    参数：algorithm（ChoiceParam 下拉）、size（ChoiceParam 下拉，3×3/5×5/7×7）
    组件：帧滑条（PanelSpec.scrub_frames）

    窗口做成下拉而非 3–7 数值滑条：中值窗口必须为奇数，滑条会放出 4×4/6×6
    这类非法取值。去斑（Despeckle）自带斑点判定、不取窗口（见 ADR-0137）。
    """

    NODE_NAME = "中值去斑"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "median_filter", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('降噪', '噪点', '杂点', '滤波', 'median', 'despeckle'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.grain"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.MEDIAN_FILTER_ALGORITHM / MEDIAN_SIZE
                    ChoiceParam("algorithm", "算法", options=MEDIAN_FILTER_ALGORITHM),
                    ChoiceParam("size", "窗口大小", options=MEDIAN_SIZE),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "用邻域中值替换像素，抹掉孤立杂点与抖动斑点（杂色重的素材再接颜色量化）：\n"
                "算法：中值滤波按窗口取中值 / 去斑自动判定斑点\n"
                "窗口大小：越大越干净、越容易糊掉细节（仅中值滤波生效）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.median_filter_sequence(
            cls.sequence(inputs),
            size=MEDIAN_SIZE.value_of(params["size"]),
            algorithm=MEDIAN_FILTER_ALGORITHM.key_of(params["algorithm"]),
        )




class MorphCleanNode(SequenceNode):
    """形态学运算：按结构元对亮/暗细节做形态学运算（清理与提取）。

    处理：backend.morphology_sequence(mode=..., radius=..., shape=...)
    参数：mode（ChoiceParam 下拉）、shape（ChoiceParam 下拉）、radius（IntParam 滑条+数值框，1..3，默认 1）
    组件：帧滑条（PanelSpec.scrub_frames）

    ⚠️ 方向是本节点最容易用错的一处：只开最能去掉亮边（白边，实测过冲 →≈0），
    只闭会**反向加重**白边（6.38 → 8.93 级）；默认「先开后闭」最均衡
    （过冲 1.72 且平坦区噪声最低）——见 ADR-0138。9 项算法与结构元形状、
    提取类（梯度 / 顶帽 / 黑帽，黑底输出）见 ADR-0179。
    """

    NODE_NAME = "形态学运算"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "morph_clean", self.NODE_NAME, NodeCategory.SEQUENCE,
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.vector-square"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                keywords=("开闭", "开运算", "闭运算", "腐蚀", "膨胀", "结构元", "形态学梯度", "白边", "morphology"),
                params=(
                    # 选项唯一源头：options.MORPH_MODE / MORPH_SHAPE
                    ChoiceParam("mode", "算法", options=MORPH_MODE),
                    ChoiceParam("shape", "结构元形状", options=MORPH_SHAPE),
                    IntParam("radius", "半径", default=1, minimum=1, maximum=3),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "按结构元处理亮/暗细节（色块交界白边、细碎亮暗点、轮廓）：\n"
                "算法：先开后闭最均衡；只开最能压掉亮边（白边）；只闭会加重亮边；"
                "腐蚀让亮区变细、膨胀让亮区变粗、先闭后开去暗点；"
                "梯度/顶帽/黑帽输出的是提取结果（黑底），不是清理画面\n"
                "结构元形状：菱形 / 方形 / 八边形（方形更照顾直角，八边形大半径时才更圆滑）\n"
                "半径：越大作用越强（1–3，默认 1）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.morphology_sequence(
            cls.sequence(inputs),
            mode=MORPH_MODE.key_of(params["mode"]),
            radius=int(params["radius"]),
            shape=MORPH_SHAPE.key_of(params["shape"]),
        )



class GaussianBlurNode(SequenceNode):
    """高斯模糊：普通低通模糊，可调半径（会糊边）。

    处理：backend.gaussian_blur_sequence(sigma=...)
    参数：sigma（FloatParam 滑条+数值框，0.1..20，默认 1.0）
    组件：帧滑条（PanelSpec.scrub_frames）

    与「保边平滑」（Kuwahara / 双边，保边缘去噪）分工：本节点是纯模糊，
    用在柔化 / 做高反差保留的底图（ADR-0181）。
    """

    NODE_NAME = "高斯模糊"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "gaussian_blur", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=("虚化", "柔化", "低通", "gaussian", "blur"),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.blur"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    FloatParam("sigma", "模糊半径 px", default=1.0, minimum=0.1, maximum=20.0),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "高斯模糊（普通模糊，边缘也会糊掉）：\n"
                "模糊半径：越大越虚\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.gaussian_blur_sequence(cls.sequence(inputs), sigma=float(params["sigma"]))


class UnsharpNode(SequenceNode):
    """锐化（USM）：非锐化掩模（数量 / 半径 / 阈值）。

    处理：backend.unsharp_mask_sequence(amount=..., radius=..., threshold=...)
    参数：amount（FloatParam 滑条+数值框，0..300 %，默认 100）、
          radius（FloatParam 滑条+数值框，0.1..20 px，默认 1.0）、
          threshold（IntParam 滑条+数值框，0..255，默认 0）
    组件：帧滑条（PanelSpec.scrub_frames）

    ⚠️ 先清理再锐化：研究存档已实测裸锐化放大过冲（ADR-0181）。
    """

    NODE_NAME = "锐化（USM）"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "unsharp_mask", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=("清晰", "sharpen", "unsharp", "反差", "边缘锐化"),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.auto-fix"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    FloatParam("amount", "数量 %", default=100.0, minimum=0.0, maximum=300.0),
                    FloatParam("radius", "半径 px", default=1.0, minimum=0.1, maximum=20.0),
                    IntParam("threshold", "阈值", default=0, minimum=0, maximum=255),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "锐化画面（先做去白边 / 去噪再锐化，否则原有白边会被放大）：\n"
                "数量：越大越锐\n"
                "半径：越大沿边缘影响范围越宽\n"
                "阈值：只有差异大于阈值的边缘才锐化（越大越只锐强边）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.unsharp_mask_sequence(
            cls.sequence(inputs),
            amount=float(params["amount"]),
            radius=float(params["radius"]),
            threshold=int(params["threshold"]),
        )


class HighPassNode(SequenceNode):
    """高反差保留：128 + (原图 − 高斯模糊)，只留高频细节（中灰 128 基线）。

    处理：backend.high_pass_sequence(radius=...)
    参数：radius（FloatParam 滑条+数值框，0.1..20 px，默认 1.0）
    组件：帧滑条（PanelSpec.scrub_frames）

    叠回原图做锐化需配合「序列叠加」的混合模式（叠加 / 柔光）——低通由
    「高斯模糊」节点承担，本节点只做高通（ADR-0181）。
    """

    NODE_NAME = "高反差保留"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "high_pass", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=("高通", "细节", "highpass", "high pass", "线稿"),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.image-filter-hdr"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    FloatParam("radius", "半径 px", default=1.0, minimum=0.1, maximum=20.0),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "高反差保留（输出中灰为底的高频细节图；要叠回原图做锐化请接「序列叠加」的混合模式）：\n"
                "半径：越大保留的细节越粗、越小只留越细的细节\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.high_pass_sequence(cls.sequence(inputs), radius=float(params["radius"]))




class PixelUpscaleNode(SequenceNode):
    """像素放大：整数倍放大每一帧（不修复伪影，只放大）。

    处理：backend.pixel_upscale_sequence(factor=..., filter=...)
    参数：factor（ChoiceParam 下拉，2×/3×/4×）、filter（ChoiceParam 下拉）
    组件：帧滑条（PanelSpec.scrub_frames）

    三种滤镜都是纯空间 1:1 滤波器，走 PyAV 进程内 av.filter.Graph（零新依赖，
    同「GIF 合成(FFmpeg)」先例）；Alpha 用最近邻整数倍块复制，不参与插值。
    epx 只支持 2×/3×（4× 触发 libavfilter 内部溢出）——见 ADR-0139。
    """

    NODE_NAME = "像素放大"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "pixel_upscale", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('放大镜', 'upscale', '整数倍', '像素画', 'epx', 'xbr', '插值'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.magnify-plus-outline"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.PIXEL_UPSCALE_FACTOR / PIXEL_UPSCALE_FILTER
                    ChoiceParam("factor", "放大倍数", options=PIXEL_UPSCALE_FACTOR),
                    ChoiceParam("filter", "放大滤镜", options=PIXEL_UPSCALE_FILTER),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "把每一帧按整数倍放大（输出尺寸 = 原尺寸 × 倍数；只放大，不修伪影）：\n"
                "放大倍数：输出尺寸是原尺寸的几倍（2× / 3× / 4×）\n"
                "放大滤镜：放大方式（平滑插值 / 像素风 / 最近邻精确复制，epx 只支持 2× 与 3×）\n"
                "输出图片序列（分辨率已放大）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.pixel_upscale_sequence(
            cls.sequence(inputs),
            factor=PIXEL_UPSCALE_FACTOR.value_of(params["factor"]),
            filter=PIXEL_UPSCALE_FILTER.key_of(params["filter"]),
        )




class HalftoneNode(SequenceNode):
    """半调网点：把每帧明暗转成网格网点（暗处点大、亮处点小），输出只有纯黑/纯白。

    处理：backend.halftone_sequence(cell=..., shape=..., angle=...)
    参数：cell（IntParam 滑条+数值框，2..64，默认 8）、shape（ChoiceParam 下拉）、angle（ChoiceParam 下拉）
    组件：帧滑条（PanelSpec.scrub_frames）

    输出是**二值**图（网点=黑）——二值/无抗锯齿正是丝印、阻焊开窗、铜层这类
    「有图形 = 有该层」图稿需要的形态。点的覆盖面积按该格墨量占比求（圆/方/菱形
    只差轮廓），故整幅黑度 ≈ 原图平均明暗；不足 1 像素的极浅点会自然消失——要避免
    这种低于工艺极限的小点，先接「色阶」把两端吸白/吸黑。网点间距以像素计，换算
    物理尺寸：间距(mm) = 像素 ÷ 该图 px/mm（px/mm = 图宽像素 ÷ 板宽 mm）。
    """

    NODE_NAME = "半调网点"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "halftone", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('加网', '网屏', 'halftone', '丝印', '阻焊', '印刷'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.dots-hexagon"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    IntParam("cell", "网点间距(px)", default=8, minimum=2, maximum=64),
                    ChoiceParam("shape", "网点形状", options=HALFTONE_SHAPE),
                    ChoiceParam("angle", "网点角度", options=HALFTONE_ANGLE),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "网点间距：网点格子的大小（越大点越粗、能表现的层次越少）\n"
                "网点形状：圆点最柔和，方点/菱形更硬朗\n"
                "网点角度：网点格子的旋转角（45° 最不容易看出行列结构）\n"
                "输出图片序列（只有纯黑/纯白，Alpha 保留）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.halftone_sequence(
            cls.sequence(inputs),
            cell=int(params["cell"]),
            shape=HALFTONE_SHAPE.key_of(params["shape"]),
            angle=int(HALFTONE_ANGLE.value_of(params["angle"])),
        )




class SamplingNode(SequenceNode):
    """抽帧：按「定义帧速/输出帧速」的比值对序列抽帧（帧率转换）。

    处理：backend.sample_frames(in_fps, out_fps)
    参数：input_fps/output_fps（IntParam spin 数值框）
    组件：帧滑条（PanelSpec.scrub_frames）
    """

    NODE_NAME = "抽帧"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "sampling", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('降帧', '帧率', 'fps', 'sample', '采样'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.view-split-horizontal"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    IntParam("input_fps", "定义帧速", default=30, minimum=1, maximum=100000, widget="spin"),
                    IntParam("output_fps", "输出帧速", default=12, minimum=1, maximum=100000, widget="spin"),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "按定义帧速与输出帧速的比值抽帧（输出帧速低于定义帧速才抽帧）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.sample_frames(
            cls.sequence(inputs),
            in_fps=int(params["input_fps"]),
            out_fps=int(params["output_fps"]),
        )



class StaticHoldNode(SequenceNode):
    """帧差静止保持（序列 → 序列）：消除录屏/视频编码在静止区域的时域噪声。

    处理：backend.static_hold_sequence(threshold, reference, neighbors)
    参数：threshold/neighbors（IntParam 滑条+数值框）、reference（ChoiceParam 下拉）
    组件：帧滑条（PanelSpec.scrub_frames）

    针对「电脑录屏 → GIF」场景（见关键 ADR-0096）：录屏编码器（H.264/HEVC）
    在静止 UI 区域留下逐帧 ±1~3 级的量化噪声，颜色量化的扩散仿色会把它
    放大成「烂噪」图案、浪费共享调色板条目并造成帧间闪烁，且使 gifsicle
    帧优化（逐像素精确比较）失效——静止区域每帧像素都不同，无法合并为
    未变化区域。本节点逐帧与参考帧逐像素比较，差值 ≤ 阈值判定为「静止」的
    像素沿用参考帧的精确值（携带保持后的版本，噪声不回流），运动区域保留
    当前帧；静止区域因此在时间轴上像素精确一致——量化取同一色板项
    （无闪烁）、gifsicle -O2/-O3 可把静止区域合并为未变化区域（体积下降）。
    """

    NODE_NAME = "帧差静止保持"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "static_hold", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('hold', '去抖动', '时域降噪', '闪烁'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.pulse"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    IntParam("threshold", "静止阈值", default=3, minimum=0, maximum=255),
                    # 选项唯一源头：options.STATIC_HOLD_REFERENCE
                    ChoiceParam("reference", "参考帧", options=STATIC_HOLD_REFERENCE),
                    IntParam("neighbors", "邻域判定", default=4, minimum=0, maximum=8),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "消除录屏/编码在静止区域留下的时域噪声（录屏 → GIF 前处理）：\n"
                "静止阈值：静止判定允许的逐通道最大差值（0–255，录屏噪声通常 1–3）\n"
                "参考帧：与哪一帧比较来判定静止\n"
                "邻域判定：周围也需静止的像素数（0–8，越大越谨慎，默认 4）\n"
                "输出图片序列（Alpha 保留）"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.static_hold_sequence(
            cls.sequence(inputs),
            threshold=int(params["threshold"]),
            reference=STATIC_HOLD_REFERENCE.key_of(params["reference"]),
            neighbors=int(params["neighbors"]),
        )



class FrameFreezeNode(SequenceNode):
    """帧冻结（序列 → 序列）：把首帧/末帧的静态内容定格延长若干帧。

    处理：backend.freeze_sequence(end, count)
    参数：end（ChoiceParam 下拉）、count（IntParam spin 数值框）
    组件：帧滑条（PanelSpec.scrub_frames）

    - 「冻结位置」：第一帧 = 在序列**开头**插入 K 份首帧副本（首帧定格在
      开头）；最后一帧 = 在序列**末尾**追加 K 份末帧副本（末帧定格在结尾）；
    - 「冻结延长帧数」：插入/追加的静态帧数（0 = 原样输出，不冻结）；
    - 冻结帧为边界帧的逐像素副本（纯静态内容，无插值/过渡），常用于
      GIF 片头定格/结尾停留。
    """

    NODE_NAME = "帧冻结"

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "frame_freeze", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('定格', '停留', 'freeze', 'hold', '片头'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.camera-burst"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                params=(
                    # 选项唯一源头：options.FREEZE_END（冻结位置：第一帧/最后一帧）。
                    ChoiceParam("end", "冻结位置", options=FREEZE_END),
                    IntParam("count", "冻结延长帧数", default=1, minimum=0, maximum=100000, widget="spin"),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "把首帧或末帧定格延长若干帧（GIF 片头定格/结尾停留）：\n"
                "冻结位置：定格在序列开头（第一帧）还是结尾（最后一帧）\n"
                "冻结延长帧数：延长插入的静态帧数（0 = 不冻结）\n"
                "输出图片序列"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        return backend.freeze_sequence(
            cls.sequence(inputs),
            end=FREEZE_END.key_of(params["end"]),
            count=int(params["count"]),
        )


class SizeProbeNode(SequenceNode):
    """取尺寸（序列 → 序列 + 数值）：读取序列尺寸并输出宽度/高度数值端口（ADR-0202）。

    处理：直写算法（无媒体后端：零拷贝 MultiOutput——原样透传序列 + 宽度/高度）
    参数：无
    组件：帧滑条（PanelSpec.scrub_frames）

    串在链中任意位置，测量「该处产物」的真值尺寸（裁剪/旋转/缩放等改动之后），
    宽度/高度可接「数值运算」或下游节点的「宽度」「高度」「%」「帧率」等数值输入端口。
    端口顺序：序列图片（透传）在前、数值端口在后（预览/帧滑条取首端口，ADR-0144）。
    """

    NODE_NAME = "取尺寸"

    # 多输出：序列端口（帧数/尺寸，按端口名前缀）+ 两个数值端口（ADR-0142）。
    METADATA_SPEC = MetadataSpec((
        MetaField("序列图片 帧数"),
        MetaField("序列图片 尺寸"),
        MetaField("宽度"),
        MetaField("高度"),
    ))

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "size_probe", self.NODE_NAME, NodeCategory.SEQUENCE,
                keywords=('宽高', '宽度', '高度', '分辨率', 'size', 'width', 'height'),
                icon=category_icon(NodeCategory.SEQUENCE, "mdi.aspect-ratio"),
                inputs=(PortDefinition("序列图片", PortType.SEQUENCE),),
                outputs=(
                    PortDefinition("序列图片", PortType.SEQUENCE),
                    PortDefinition("宽度", PortType.NUMBER, show_name=True),
                    PortDefinition("高度", PortType.NUMBER, show_name=True),
                ),
                panel=PanelSpec(scrub_frames=True),
            ),
            help=(
                "输入图片序列\n"
                "读取序列尺寸并输出宽度/高度数值（序列原样透传）\n"
                "串在链中任意位置可测得该处产物尺寸（如裁剪/旋转/缩放之后）；"
                "宽度/高度可接「数值运算」或下游的「宽度」「高度」「%」「帧率」数值输入端口\n"
                "输出图片序列（原样）+ 宽度、高度数值"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend):
        artifact = cls.sequence(inputs)
        if not artifact.frames:
            raise ValueError("取尺寸：输入序列为空")
        return MultiOutput({
            "序列图片": artifact,
            "宽度": float(artifact.width),
            "高度": float(artifact.height),
        })
