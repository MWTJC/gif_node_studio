"""检索框回车添加节点：与唯一焦点节点自动连线（ADR-0186）。

纯函数口径（便于单测，不碰 Qt）：

- 焦点节点 = 画布上**恰好 1 个**选中的 StudioNode（不要求完整显示在视图内）；
- 焦点节点须**恰好 1 个**输出端口的类型能匹配新节点某个输入端口：
  多个可用输出（序列剃刀 段A/段B、通道分离 R/G/B/A、GIF 合成 产物+清单 等）
  视为语义不明 → 不连线；
- 新节点按声明顺序取**第一个**同类型输入端口（如「序列叠加」连到第一端口「序列A」=主输入）；
- 没有可用组合 → 返回 None（照常添加、不连线）。
"""

from __future__ import annotations


def pick_auto_connection(source_definition, new_definition):
    """返回 ``(源输出端口名, 新节点输入端口名)`` 或 ``None``（见模块 docstring）。"""
    input_types = [port.type for port in new_definition.inputs]
    compatible_outputs = [port for port in source_definition.outputs if port.type in input_types]
    if len(compatible_outputs) != 1:
        return None
    source_port = compatible_outputs[0]
    for input_port in new_definition.inputs:
        if input_port.type == source_port.type:
            return source_port.name, input_port.name
    return None  # pragma: no cover - 上面已保证同类型输入存在
