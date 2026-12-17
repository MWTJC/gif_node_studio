"""导入预设的「可撤销重放」（ADR-0162）。

背景：NodeGraphQt ``deserialize_session(..., clear_undo_stack=True)`` 的
``_deserialize`` 不走撤销栈建节点（只有连线入栈），因此合并导入天然不可撤销，
且必须清空旧历史。

做法：在单个撤销宏「导入预设」里用公开 API 逐节点重放清洗后的会话数据：

- 节点：``graph.create_node(..., selected=False, push_undo=True)``（``NodeAddedCmd``；
  撤销删节点并发 ``nodes_deleted``，重做重加节点并发 ``node_created`` 供 UI 重绑）；
- 节点属性/参数：``set_property(..., push_undo=False)``——节点对象在撤销/重做间
  复用，模型值随之保留，不额外占撤销命令；
- 连线：``out_port.connect_to(in_port, emit_signal=False)``（``PortConnectedCmd``）。

调用前置条件：``data`` 已经 ``sanitize_session_data`` 清洗（旧参数丢弃、
choice 回退、非法连线剔除）。
"""

from __future__ import annotations

from loguru import logger
from NodeGraphQt import BackdropNode

IMPORT_MACRO_LABEL = "导入预设"

# 重放时照搬的普通属性（name/pos 由 create_node 处理；width/height 仅背景框；
# selected 由导入后的选中策略统一决定；icon/subgraph_session 不是模型属性）。
_PLAIN_PROPS = ("disabled", "visible", "layout_direction")


def replay_session_import(graph, data: dict) -> list:
    """把会话数据以单个撤销宏合并进 graph；返回新建节点列表（按存档节点顺序）。"""
    # view 级清空旧选中（不写撤销栈）：create_node(push_undo=True) 会把
    # 「当前选中节点」逐个 set_property('selected', False, push_undo=True)，
    # 不清会把选中命令混进导入宏。
    for node in graph.all_nodes():
        node.view.setSelected(False)

    nodes_data = data.get("nodes")
    if not isinstance(nodes_data, dict):
        nodes_data = {}

    created: list = []
    old_to_new: dict[str, object] = {}
    graph.begin_undo(IMPORT_MACRO_LABEL)
    try:
        for old_id, n_data in nodes_data.items():
            if not isinstance(n_data, dict):
                continue
            type_ = n_data.get("type_")
            if not isinstance(type_, str) or type_ not in graph.node_factory.nodes:
                continue  # 未注册类型：清洗阶段已记入报告
            try:
                node = graph.create_node(
                    type_,
                    name=n_data.get("name"),
                    selected=False,
                    pos=n_data.get("pos"),
                    push_undo=True,
                )
            except Exception as exc:
                logger.warning("导入跳过节点 {}（{}）：{}", old_id, type_, exc)
                continue
            for prop in _PLAIN_PROPS:
                if prop in n_data:
                    node.set_property(prop, n_data[prop], push_undo=False)
            if isinstance(node, BackdropNode):
                for prop in ("width", "height"):
                    if prop in n_data:
                        node.set_property(prop, n_data[prop], push_undo=False)
            custom = n_data.get("custom")
            if isinstance(custom, dict):
                for prop, value in custom.items():
                    if prop == "node_parameters":
                        # 旧存档遗留的参数副本（EmbeddedPanelWidget 的 widget 值）：
                        # 写入会触发面板 set_values → changed → _params_changed，
                        # 把未同步控件默认值当作新值压进撤销宏；面板值由调用方按
                        # 扁平参数同步，保存时 update_model 会重写该副本。
                        continue
                    node.set_property(prop, value, push_undo=False)
            old_to_new[old_id] = node
            created.append(node)

        for connection in data.get("connections") or []:
            if not isinstance(connection, dict):
                continue
            in_ep, out_ep = connection.get("in"), connection.get("out")
            if not (isinstance(in_ep, (list, tuple)) and len(in_ep) == 2):
                continue
            if not (isinstance(out_ep, (list, tuple)) and len(out_ep) == 2):
                continue
            in_node = old_to_new.get(in_ep[0])
            out_node = old_to_new.get(out_ep[0])
            if in_node is None or out_node is None:
                continue  # 端点节点未创建（未知类型 / 创建失败）→ 忽略该连线
            in_port = in_node.inputs().get(in_ep[1])
            out_port = out_node.outputs().get(out_ep[1])
            if in_port is None or out_port is None:
                continue
            if in_port.model.connected_ports and not in_port.multi_connection():
                continue
            out_port.connect_to(in_port, emit_signal=False)
    finally:
        graph.end_undo()
    return created


def select_nodes_view_only(graph, nodes) -> None:
    """只选中给定节点（view 级，不写撤销栈）：先清全部选择、再选目标。"""
    for node in graph.all_nodes():
        node.view.setSelected(False)
    for node in nodes:
        node.view.setSelected(True)
