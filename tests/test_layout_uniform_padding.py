"""智能布局背景板内边距统一贴合内容（ADR-0206 修订 ADR-0151 缺陷 5）。

两个布局后端（ELK 默认 / v2 compound）组框内边距一律 = 统一常量（40px），
不再继承存档里手调的大留白；空背景框仍按固定尺寸块参与布局（尺寸不变）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.core.compound_layout import GroupBox, layout_compound
from gif_node_studio.core.graph_layout import GraphNode

pytestmark = pytest.mark.decision("206")


def _pads(backdrop, members):
    x, y, w, h = backdrop.x_pos(), backdrop.y_pos(), backdrop.view.width, backdrop.view.height
    cx0 = min(n.x_pos() for n in members)
    cy0 = min(n.y_pos() for n in members)
    cx1 = max(n.x_pos() + n.view.width for n in members)
    cy1 = max(n.y_pos() + n.view.height for n in members)
    return (cx0 - x, cy0 - y, x + w - cx1, y + h - cy1)


def test_elk_backdrop_padding_is_uniform_after_layout(qt_app, monkeypatch):
    monkeypatch.setenv("GIF_NS_LAYOUT", "elk")
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.backdrop import EditableBackdropNode
    from gif_node_studio.nodes.export_nodes import IconComposeNode
    from gif_node_studio.nodes.input_nodes import BlankSequenceNode
    from gif_node_studio.ui.hotkeys.hotkey_functions import layout_graph_smart

    graph = NodeGraph()
    graph.node_factory.clear_registered_nodes()
    graph.register_node(EditableBackdropNode, alias="Backdrop")
    for cls in (BlankSequenceNode, IconComposeNode):
        graph.register_node(cls)
    sources = [graph.create_node(BlankSequenceNode.type_, name=f"源{i}", pos=[i * 140, i * 90]) for i in range(3)]
    icon = graph.create_node(IconComposeNode.type_, name="ICO")
    for source, port in zip(sources, ("256", "128", "64")):
        source.outputs()["序列图片"].connect_to(icon.inputs()[port])
    members = sources + [icon]
    backdrop = graph.create_node(EditableBackdropNode.type_, name="背景")
    backdrop.wrap_nodes(members)

    # 用户手动把背景板四边各拉大 200px
    x, y, w, h = backdrop.x_pos(), backdrop.y_pos(), backdrop.view.width, backdrop.view.height
    backdrop.set_pos(x - 200, y - 200)
    backdrop.set_property("width", w + 400, push_undo=False)
    backdrop.set_property("height", h + 400, push_undo=False)
    assert min(_pads(backdrop, members)) > 200  # 布局前确实是大留白

    layout_graph_smart(graph)
    for pad in _pads(backdrop, members):
        # ELK 组框会多出几像素（端口/取整），统一边距 ≈ 40px、远小于布局前的大留白
        assert 39.0 <= pad <= 50.0, f"布局后应统一约 40px 贴合，实际 {pad}"


def test_compound_layout_padding_is_uniform():
    node = GraphNode("a", 180.0, 90.0)
    group = GroupBox("g", -300.0, -300.0, 1400.0, 1000.0)
    pos, rects = layout_compound([node], [], [group], {"a": (0.0, 0.0)})
    gx, gy, gw, gh = rects["g"]
    assert (gw, gh) == pytest.approx((260.0, 170.0))  # 180+40+40 × 90+40+40
    ax, ay = pos["a"]
    assert (ax - gx, ay - gy) == pytest.approx((40.0, 40.0))
    assert (gx + gw - (ax + 180.0), gy + gh - (ay + 90.0)) == pytest.approx((40.0, 40.0))


def test_empty_backdrop_keeps_size_after_layout(qt_app, monkeypatch):
    monkeypatch.setenv("GIF_NS_LAYOUT", "elk")
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.backdrop import EditableBackdropNode
    from gif_node_studio.nodes.input_nodes import BlankSequenceNode
    from gif_node_studio.ui.hotkeys.hotkey_functions import layout_graph_smart

    graph = NodeGraph()
    graph.node_factory.clear_registered_nodes()
    graph.register_node(EditableBackdropNode, alias="Backdrop")
    graph.register_node(BlankSequenceNode)
    graph.create_node(BlankSequenceNode.type_, name="节点", pos=[0, 0])
    backdrop = graph.create_node(EditableBackdropNode.type_, name="空背景", pos=[600, 200])
    backdrop.set_property("width", 320, push_undo=False)
    backdrop.set_property("height", 220, push_undo=False)

    layout_graph_smart(graph)
    assert backdrop.view.width == pytest.approx(320.0, abs=1.5)
    assert backdrop.view.height == pytest.approx(220.0, abs=1.5)
