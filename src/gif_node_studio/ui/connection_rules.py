"""端口连接合法性规则（单一事实源，ADR-0161）。

规则来源：``StudioNode.definition`` 的 ``PortDefinition.type``（MANIFEST / SEQUENCE）。
三处共用同一判定：

- ``ui/studio_viewer.py`` 的 ``StudioViewer``（拖拽建线前拦截）；
- ``ui/session.py`` 的 ``sanitize_session_data``（读档/导入时剔除存档里的非法连线）；
- ``ui/ui.py`` 的 ``_connection_type_mismatch``（执行计划校验 / 程序化建线遥测）。

只吃 ``NodeDefinition``（可为 None），不依赖 Qt 图形项，也不实例化节点。
"""

from __future__ import annotations

from ..nodes.definitions import NodeDefinition, PortType

_PORT_TYPE_LABELS: dict[PortType, str] = {
    PortType.MANIFEST: "格式化清单",
    PortType.SEQUENCE: "序列图片",
    PortType.NUMBER: "数值",
}


def port_type_of(
    definition: NodeDefinition | None, port_name: str, *, is_input: bool
) -> PortType | None:
    """按节点定义查端口的数据类型；无定义或端口名不匹配返回 None。"""
    if definition is None:
        return None
    ports = definition.inputs if is_input else definition.outputs
    for port in ports:
        if port.name == port_name:
            return port.type
    return None


def port_type_label(port_type) -> str:
    """端口类型的中文显示名（状态栏提示 / 读取报告文案用）。"""
    return _PORT_TYPE_LABELS.get(port_type, str(port_type))


def connection_type_mismatch(
    source_definition: NodeDefinition | None,
    source_title: str,
    out_port_name: str,
    target_definition: NodeDefinition | None,
    target_title: str,
    in_port_name: str,
) -> str | None:
    """端口类型不符时返回用户可读的中文原因；类型一致或任一侧未知返回 None。"""
    expected = port_type_of(target_definition, in_port_name, is_input=True)
    actual = port_type_of(source_definition, out_port_name, is_input=False)
    if expected is None or actual is None or expected == actual:
        return None
    return (
        f"非法连接：{source_title}.{out_port_name}（{port_type_label(actual)}）"
        f" → {target_title}.{in_port_name}（{port_type_label(expected)}）"
    )
