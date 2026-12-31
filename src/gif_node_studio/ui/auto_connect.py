"""检索框回车添加节点：与唯一焦点节点自动连线（ADR-0186 / ADR-0202）。

纯函数口径（便于单测，不碰 Qt）：

- 焦点节点 = 画布上**恰好 1 个**选中的 StudioNode（不要求完整显示在视图内）；
- 源输出匹配目标：**优先取与目标首个输入端口同类型**的源输出；该类型源输出
  恰 1 个即取它（例如「取尺寸」的 序列图片/宽度/高度 三输出接到「GIF 合成」
  这类带数值输入的节点时，仍按首个输入端口「序列图片」连序列，ADR-0202）；
  否则回退旧口径——按目标全部输入端口类型筛选，可匹配输出恰 1 个才连；
- 多个可用输出且回退后仍不唯一（序列剃刀 段A/段B、通道分离 R/G/B/A 等）视为
  语义不明 → 不连线；
- 新节点按声明顺序取**第一个**同类型输入端口（如「序列叠加」连到第一端口「序列A」=主输入）；
- 没有可用组合 → 返回 None（照常添加、不连线）。
"""

from __future__ import annotations


def pick_auto_connection(source_definition, new_definition):
    """返回 ``(源输出端口名, 新节点输入端口名)`` 或 ``None``（见模块 docstring）。"""
    if not new_definition.inputs:
        return None
    target_inputs = list(new_definition.inputs)
    # 优先按目标首个输入端口类型取源输出（单一匹配即认，解决源带数值输出时的歧义）
    first_type = target_inputs[0].type
    preferred = [port for port in source_definition.outputs if port.type == first_type]
    if len(preferred) == 1:
        source_port = preferred[0]
    else:
        # 回退旧口径：全部输入端口类型都可参与匹配，但必须唯一
        input_types = [port.type for port in target_inputs]
        compatible = [port for port in source_definition.outputs if port.type in input_types]
        if len(compatible) != 1:
            return None
        source_port = compatible[0]
    for input_port in target_inputs:
        if input_port.type == source_port.type:
            return source_port.name, input_port.name
    return None  # pragma: no cover - 上面已保证同类型输入存在
