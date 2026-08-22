"""节点/参数/端口定义：与 Qt 无关的纯声明层。

- PortType / NodeCategory / PortDefinition —— 端口与分类枚举；
- ParamDefinition 及全部参数子类 —— 节点参数声明（isinstance 分派面板控件）；
- NodeDefinition —— 节点完整定义（kind/title/category/端口/参数），
  并在构造期做 enabled_when 互斥规则一致性校验。
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from typing import Any, ClassVar

from ..core.options import ChoiceGroup

class PortType(str, Enum):
    MANIFEST = "manifest"
    SEQUENCE = "sequence"




class NodeCategory(str, Enum):
    INPUT = "输入"
    PREFORMAT = "预格式化"
    FORMAT = "格式化"
    SEQUENCE = "序列处理"
    PROCESS = "一般处理"
    MOTION = "动效处理"
    CHANNEL = "通道处理"
    OUTPUT = "输出"
    ANALYSIS = "分析"
    BACKDROP = "背景"


@dataclass(frozen=True)


class PortDefinition:
    name: str
    type: PortType
    show_name: bool = False  # 是否在节点上显示端口名；多输入/输出节点置 True 便于区分端口


@dataclass(frozen=True)


class ParamDefinition:
    """参数定义基类：具体参数类型由子类表达（不再用 kind 字符串区分）。

    子类（IntParam/FloatParam/BoolParam/ChoiceParam/FileParam 族）各自携带
    类型专属字段，面板按 ``isinstance`` 分派控件。公共字段：
    - ``name`` —— 参数键（预设持久化、execute 取参、crop_overlay 接管均按此）；
    - ``label`` —— 面板行标签；
    - ``default`` —— 默认值（类型由具体子类约定，基类保持 Any）；
    - ``enabled_when`` —— 互斥启用规则。
    """

    name: str
    label: str
    default: Any = None
    enabled_when: tuple[str, tuple[str, ...]] | None = None
    # 互斥启用规则 (依赖参数名, 允许取值集合)：当依赖参数的值不在集合内时，
    # 该参数对应的控件在面板中置灰（disabled），避免用户调整无效参数
    # （如黑白模式下颜色数、仿色算法非「图案」时的阈值图/均匀色阶）。


@dataclass(frozen=True)


class IntParam(ParamDefinition):
    """整数数值参数：有范围时默认滑条+数值框；``widget="spin"`` 时仅数值框。"""

    minimum: int | None = None
    maximum: int | None = None
    widget: str = ""  # "" = 默认（有范围时 slider+数值框）；"spin" = 仅数值框（如截取持续时长/帧数）


@dataclass(frozen=True)


class FloatParam(ParamDefinition):
    """浮点数值参数：有范围时默认滑条+数值框；``widget="spin"`` 时仅数值框。"""

    minimum: float | None = None
    maximum: float | None = None
    widget: str = ""  # "" = 默认（有范围时 slider+数值框）；"spin" = 仅数值框（如截取持续时长/帧数）


@dataclass(frozen=True)


class BoolParam(ParamDefinition):
    """布尔参数（面板显示为勾选框）。"""


@dataclass(frozen=True)


class ColorParam(ParamDefinition):
    """颜色参数：面板显示色块按钮，点击弹出 ``QColorDialog`` 选取颜色。

    值以 ``'#rrggbb'`` 十六进制字符串持久化/传参（预设序列化友好），
    由 ``ColorPickerWidget`` 提供控件。
    """


@dataclass(frozen=True)


class ChoiceParam(ParamDefinition):
    """下拉选择参数：``choices`` 手写选项元组，或提供 ``options=ChoiceGroup`` 作为唯一源头。

    提供 ``options`` 时：``choices``/``default`` 一律由选项组派生，无需再手写
    平行列表与默认值；任何标签漂移（默认值不在选项内、``choices`` 与选项组
    标签不一致）构造即报错。
    """

    choices: tuple[str, ...] = ()
    options: ChoiceGroup | None = None
    # choice 参数的选项唯一源头（options.py ChoiceGroup）：提供后
    # choices/default 一律由它派生，无需再手写平行列表与默认值。

    def __post_init__(self) -> None:
        # 提供 options 时：choices/default 由选项组派生；
        # 任何标签漂移（默认值不在选项内、choices 与选项组标签不一致）构造即报错。
        if self.options is not None:
            if not self.choices:
                object.__setattr__(self, "choices", self.options.labels)
            elif self.choices != self.options.labels:
                raise ValueError(
                    f"参数 {self.name}: choices 与 options.labels 不一致（{self.choices} vs {self.options.labels}）"
                )
            if self.default is None:
                object.__setattr__(self, "default", self.options.default)
        # 通用一致性校验（手写 choices 的 choice 参数同样受益）：
        # 默认值必须落在选项内，杜绝「改了一处漏了另一处」的漂移。
        # （enabled_when 的允许取值属于**被依赖参数**的选项，需在 NodeDefinition
        #  层校验——那里才有全部参数的上下文。）
        if self.choices:
            if self.default not in self.choices:
                raise ValueError(f"参数 {self.name}: 默认值 {self.default!r} 不在选项 {self.choices} 内")


@dataclass(frozen=True)


class FileParam(ParamDefinition):
    """文件/路径选择参数基类：对话框行为由子类的 ``dialog``/``filter`` 类常量决定。

    - ``dialog``：``"open"`` 打开文件 | ``"directory"`` 选择目录 | ``"save"`` 保存路径；
    - ``filter``：文件对话框过滤器文本（``"open"``/``"save"`` 使用）。
    """

    dialog: ClassVar[str] = "open"
    filter: ClassVar[str] = "所有文件 (*)"


@dataclass(frozen=True)


class VideoFileParam(FileParam):
    """打开视频文件（mp4/mkv/mov/webm/avi）。"""

    filter: ClassVar[str] = "视频 (*.mp4 *.mkv *.mov *.webm *.avi)"


@dataclass(frozen=True)


class ImageFileParam(FileParam):
    """打开图片文件（png/jpg/jpeg/webp/bmp）。"""

    filter: ClassVar[str] = "图片 (*.png *.jpg *.jpeg *.webp *.bmp)"


@dataclass(frozen=True)


class GifFileParam(FileParam):
    """打开 GIF 文件。"""

    filter: ClassVar[str] = "GIF (*.gif)"


@dataclass(frozen=True)


class DirectoryParam(FileParam):
    """选择目录。"""

    dialog: ClassVar[str] = "directory"


@dataclass(frozen=True)


class SaveGifParam(FileParam):
    """保存 GIF 路径（导出对话框）。"""

    dialog: ClassVar[str] = "save"
    filter: ClassVar[str] = "GIF (*.gif)"


@dataclass(frozen=True)


class PaletteFileParam(FileParam):
    """gifsicle 固定色板文件（GIF 优化节点）：文本色板（每行 ``r g b`` 或
    ``#rrggbb``）或 GIF 文件的全局色表。"""

    filter: ClassVar[str] = "色板文件 (*.txt *.gif);;文本色板 (*.txt);;GIF (*.gif)"


@dataclass(frozen=True)


class NodeDefinition:
    kind: str
    title: str
    category: NodeCategory
    inputs: tuple[PortDefinition, ...] = ()
    outputs: tuple[PortDefinition, ...] = ()
    params: tuple[ParamDefinition, ...] = ()

    def __post_init__(self) -> None:
        # 互斥规则（enabled_when）一致性校验：被依赖参数必须存在，且允许取值
        # 集合 ⊆ 被依赖参数的选项——这里才有全部参数的上下文。任何漂移
        # （如选项组改名后互斥规则没跟着改）在节点声明时立刻报错。
        by_name = {parameter.name: parameter for parameter in self.params}
        for parameter in self.params:
            if parameter.enabled_when is None:
                continue
            watch, allowed = parameter.enabled_when
            watched = by_name.get(watch)
            if watched is None:
                raise ValueError(f"参数 {parameter.name}: enabled_when 依赖的参数 {watch!r} 不存在")
            if isinstance(watched, ChoiceParam) and watched.choices:
                extra = set(allowed) - set(watched.choices)
                if extra:
                    raise ValueError(
                        f"参数 {parameter.name}: enabled_when 引用了依赖参数 {watch!r} "
                        f"的未知选项 {sorted(extra)}（可用：{watched.choices}）"
                    )

    def default_params(self) -> dict[str, Any]:
        return {parameter.name: deepcopy(parameter.default) for parameter in self.params}
