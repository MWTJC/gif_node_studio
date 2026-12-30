"""执行计划构造与输入解析（GUI 与 CLI 共用，纯函数、不持窗口状态）。

从 ``ui/ui.py`` 抽出的公共执行口径（ADR-0190）：

- ``build_execution_plan(order)`` —— 由节点列表构造顺序计划
  （``(node_id, node_class, params, upstream)``），含端口类型校验、端口驱动
  参数（ADR-0170）声明下发与环形连接兜底（``ensure_acyclic``）；
- ``resolve_step_inputs(step, produced)`` —— 把一步的上游条目解析为
  ``(inputs, params)``：多输出按输出端口名取值、未连接端口占位 ``None``、
  连线值覆盖同名数值参数（越界钳制）。

只依赖节点对象的最小鸭子接口（``id`` / ``definition`` / ``params`` /
``input_ports()`` / ``NODE_NAME`` / ``output_data``）与 NodeGraphQt 端口对象
（``name()`` / ``connected_ports()`` / ``node()``），不碰 Qt 控件与窗口。
"""

from __future__ import annotations

import math
from typing import Any

from loguru import logger

from ..core.domain import MultiOutput
from ..nodes.definitions import FloatParam, IntParam
from ..ui.connection_rules import connection_type_mismatch


def connection_type_mismatch_ports(input_port, output_port) -> str | None:
    """返回端口类型不符的描述；类型匹配时返回 None。

    规则单一事实源在 ``connection_rules.connection_type_mismatch``（与拖拽拦截、
    存档清洗共用，ADR-0161）。
    """
    in_node = input_port.node()
    out_node = output_port.node()
    return connection_type_mismatch(
        getattr(out_node, "definition", None),
        out_node.name(),
        output_port.name(),
        getattr(in_node, "definition", None),
        in_node.name(),
        input_port.name(),
    )


def coerce_port_number(
    value, *, is_int: bool, minimum: float | None, maximum: float | None, label: str
) -> float | int:
    """把数值端口传来的值转为目标参数值（ADR-0170）：

    - 非数值 / NaN / inf → 清晰中文 ValueError（不静默写坏参数）；
    - 整数参数四舍五入取整；
    - 超出参数声明 min/max → 钳制到范围内（「异常值回归正常」，同 trim 先例 ADR-0156）。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"数值端口提供的「{label}」不是有效数值：{value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"数值端口提供的「{label}」不是有限数值：{value!r}")
    result: float | int = int(round(number)) if is_int else number
    if minimum is not None and result < minimum:
        logger.warning("数值端口「{}」输入 {} 小于下限 {}，已钳制", label, result, minimum)
        result = int(minimum) if is_int else float(minimum)
    if maximum is not None and result > maximum:
        logger.warning("数值端口「{}」输入 {} 超过上限 {}，已钳制", label, result, maximum)
        result = int(maximum) if is_int else float(maximum)
    return result


def ensure_acyclic(node_ids, edges, titles) -> None:
    """运行前 DAG 校验：环形连接（反馈回路）抛清晰中文错误（ADR-0170）。

    NodeGraphQt 0.6.44 只在交互拖拽时拒绝成环：程序化 ``connect_to`` 的 acyclic
    条件写反、存档反序列化（PortConnectedCmd.redo）不查环。数值端口让「产物数值
    回灌参数」的反馈环更有现实意义，故在构计划时兜底检测。
    """
    indegree = {node_id: 0 for node_id in node_ids}
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
    for source, target in edges:
        if source in indegree and target in indegree:
            adjacency[source].append(target)
            indegree[target] += 1
    queue = [node_id for node_id, degree in indegree.items() if degree == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for target in adjacency[current]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if visited != len(node_ids):
        stuck = [titles.get(node_id, str(node_id)) for node_id, degree in indegree.items() if degree > 0]
        raise ValueError(f"检测到环形连接（反馈回路）：{'、'.join(stuck)}；请断开环路后再运行")


def ancestor_order(node) -> list[Any]:
    """祖先节点（含自身，拓扑后序）：深度优先按输入连线收集。

    背景框等无端口节点按「无祖先」处理（同 ui._ancestors）。
    """
    order: list[Any] = []
    seen: set[Any] = set()

    def visit(current) -> None:
        if current.id in seen:
            return
        seen.add(current.id)
        get_inputs = getattr(current, "connected_input_nodes", None)
        for nodes in (get_inputs().values() if get_inputs is not None else ()):
            for parent in nodes:
                visit(parent)
        order.append(current)

    visit(node)
    return order


def build_execution_plan(order) -> list[tuple]:
    """按拓扑序节点列表构造执行计划（同 MainWindow._execution_plan 口径）。"""
    planned_ids = {node.id for node in order}
    plan: list[tuple] = []
    edges: list[tuple[str, str]] = []
    for current in order:
        params = dict(current.params)
        input_defs = {port.name: port for port in current.definition.inputs}
        params_by_name = {parameter.name: parameter for parameter in current.definition.params}
        upstream: list[tuple] = []
        for input_port in current.input_ports():
            # 端口驱动参数声明（PortDefinition.param，ADR-0170）：把目标参数名
            # 与类型/范围随上游条目下发给工作线程（工作线程不得反查定义/实例化
            # 节点——那会在线程外创建 Qt 对象）。
            port_def = input_defs.get(input_port.name())
            override = None
            if port_def is not None and port_def.param:
                parameter = params_by_name.get(port_def.param)
                if isinstance(parameter, (IntParam, FloatParam)):
                    override = (
                        port_def.param,
                        isinstance(parameter, IntParam),
                        parameter.minimum,
                        parameter.maximum,
                    )
            connected = list(input_port.connected_ports())
            if not connected:
                # 未连接的输入端口生成占位条目：多输入节点（如 RGBA 通道合并
                # 的透明度通道可空）必须能区分「未连接」与「连接了空值」——
                # 占位条目在 resolve_step_inputs 里解析为 None 输入。
                upstream.append(("none", None, "", override))
                continue
            for output_port in connected:
                mismatch = connection_type_mismatch_ports(input_port, output_port)
                if mismatch is not None:
                    raise ValueError(mismatch)
                node = output_port.node()
                # 记录上游输出端口名：多输出节点（如 RGBA 通道分离）按端口名
                # 取出对应值；单输出节点输出端口名无影响（值即整个产物）。
                source = ("planned", node.id) if node.id in planned_ids else ("value", node.output_data)
                upstream.append((*source, output_port.name(), override))
                if node.id in planned_ids:
                    edges.append((node.id, current.id))
        plan.append((current.id, type(current), params, upstream))
    # 环形连接兜底（ADR-0170）：NodeGraphQt 只在交互拖拽拒绝成环，程序化
    # 建线/存档反序列化可绕过；环会让拓扑序错位（produced 缺键/读旧缓存）。
    ensure_acyclic(
        [node.id for node in order],
        edges,
        {node.id: node.NODE_NAME for node in order},
    )
    return plan


def resolve_step_inputs(step, produced: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
    """解析一步的上游条目 → ``(inputs, params)``（与 ui._execute_step 同源口径）。

    - ``source_kind == "none"``：未连接端口 → ``None``；
    - ``"planned"``：取本次计划内已产出结果 ``produced[value]``；
    - ``"value"``：上游不在本次计划内 → 直接使用其 ``output_data``；
    - 多输出（``MultiOutput``）按上游输出端口名取出对应分支；
    - 端口驱动参数覆盖：连线有值 → 覆盖参数副本（``params`` 复制一份，不改计划）。
    """
    _node_id, _node_class, params, upstream = step
    resolved_params = dict(params)
    inputs: list[Any] = []
    for entry in upstream:
        source_kind, value, port_name, override = entry
        if source_kind == "none":
            resolved = None
        else:
            result = produced[value] if source_kind == "planned" else value
            if isinstance(result, MultiOutput) and port_name:
                resolved = result.ports.get(port_name)
            else:
                resolved = result
        inputs.append(resolved)
        if override is not None and resolved is not None:
            param_name, is_int, minimum, maximum = override
            resolved_params[param_name] = coerce_port_number(
                resolved,
                is_int=is_int,
                minimum=minimum,
                maximum=maximum,
                label=param_name,
            )
    return inputs, resolved_params
