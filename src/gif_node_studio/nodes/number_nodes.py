"""数值节点：数值常数 + 数值运算（PortType.NUMBER 端口，见 ADR-0168）。

数值端口承载标量数值；常数节点是数值源，运算节点把两个数值按运算方式
（`core.options.MATH_OP`：加/减/乘/除以/取模/最小/最大）算出结果。
两者都不产生预览，面板声明 `PanelSpec(no_preview=True)` 不生成预览框。
"""

from __future__ import annotations

import math
from typing import Any

from ..core.options import MATH_OP
from ..media.backend import MediaBackend
from .definitions import (
    ChoiceParam,
    FloatParam,
    NodeCategory,
    NodeDefinition,
    PanelSpec,
    PortDefinition,
    PortType,
)
from .icon_resource import category_icon
from .metadata_spec import NUMBER_META
from .node_base import StudioNode


def _require_number(inputs: list[Any], index: int, label: str) -> float:
    """取数值输入：未连接（None）或非有限数字抛清晰中文错误。"""
    value = inputs[index] if index < len(inputs) else None
    if value is None:
        raise ValueError(f"数值运算：输入 {label} 未连接")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"数值运算：输入 {label} 不是数值（{value!r}）")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"数值运算：输入 {label} 不是有限数值")
    return number


class NumberConstantNode(StudioNode):
    """数值常数：输出面板设定的固定数值。

    处理：直写算法（无媒体后端：返回参数 value）
    参数：value（FloatParam spin 数值框）
    组件：无预览（PanelSpec.no_preview）
    """

    NODE_NAME = "数值常数"

    # 数值节点产物是单值数字 → 基础字段「数值」（ADR-0168）。
    METADATA_SPEC = NUMBER_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "number_constant", self.NODE_NAME, NodeCategory.NUMBER,
                keywords=('数字', '常量', '参数', 'number', 'value'),
                icon=category_icon(NodeCategory.NUMBER, "mdi6.numeric"),
                outputs=(PortDefinition("数值", PortType.NUMBER, show_name=True),),
                params=(
                    FloatParam(
                        "value", "数值", default=1.0,
                        minimum=-1000000.0, maximum=1000000.0, widget="spin",
                    ),
                ),
                panel=PanelSpec(no_preview=True),
            ),
            help=(
                "无输入\n"
                "输出一个固定数值，可接到数值运算或「帧率」「%」「宽度」「高度」等数值输入端口\n"
                "数值：要输出的数字\n"
                "输出数值"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend: MediaBackend) -> float:
        value = float(params.get("value", 0.0))
        if not math.isfinite(value):
            raise ValueError("数值常数：数值必须是有限数字")
        return value


class NumberMathNode(StudioNode):
    """数值运算：对 A、B 两个数值端口按运算方式计算结果。

    处理：直写算法（MATH_OP 键分支：加/减/乘/除以/取模/最小/最大）
    参数：op（ChoiceParam 下拉，选项 MATH_OP）
    组件：无预览（PanelSpec.no_preview）
    """

    NODE_NAME = "数值运算"

    # 数值节点产物是单值数字 → 基础字段「数值」（ADR-0168）。
    METADATA_SPEC = NUMBER_META

    def __init__(self):
        super().__init__(
            definition=NodeDefinition(
                "number_math", self.NODE_NAME, NodeCategory.NUMBER,
                keywords=('计算', '加减乘除', 'math', '表达式'),
                icon=category_icon(NodeCategory.NUMBER, "mdi6.calculator-variant"),
                inputs=(
                    PortDefinition("A", PortType.NUMBER, show_name=True),
                    PortDefinition("B", PortType.NUMBER, show_name=True),
                ),
                outputs=(PortDefinition("结果", PortType.NUMBER, show_name=True),),
                params=(ChoiceParam("op", "运算", options=MATH_OP),),
                panel=PanelSpec(no_preview=True),
            ),
            help=(
                "输入两个数值（接常数节点或素材的数值输出端口）\n"
                "按运算方式算出结果：加/减/乘/除以/取模/最小/最大\n"
                "输出数值"
            ),
        )

    @classmethod
    def execute(cls, inputs, params, backend: MediaBackend) -> float:
        a = _require_number(inputs, 0, "A")
        b = _require_number(inputs, 1, "B")
        key = MATH_OP.key_of(str(params.get("op", MATH_OP.default)))
        if key == "add":
            result = a + b
        elif key == "sub":
            result = a - b
        elif key == "mul":
            result = a * b
        elif key == "div":
            if b == 0:
                raise ValueError("数值运算：除数不能为 0")
            result = a / b
        elif key == "mod":
            if b == 0:
                raise ValueError("数值运算：取模除数不能为 0")
            result = a % b
        elif key == "min":
            result = min(a, b)
        elif key == "max":
            result = max(a, b)
        else:
            raise ValueError(f"数值运算：未知运算方式 {key!r}")
        if not math.isfinite(result):
            raise ValueError("数值运算：结果不是有限数值")
        return result
