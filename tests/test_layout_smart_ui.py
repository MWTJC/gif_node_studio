"""智能布局 UI 适配层（hotkey_functions.layout_graph_smart）离屏测试。

覆盖：
- 全图布局：7 空白序列 → ICO 合成（EXPORT 锚），7 直连输入同列扇入、
  方向保持；背景框重设后成员仍在框内；
- 撤销往返：一次 Ctrl+Z（graph.undo()）恢复全部位置与框尺寸；
- 选中作用域：选中 ≥2 只动选中集（游离节点不动）；
- 背景框闭合：选中组内节点自动扩展到整组（含未选中的组内成员），
  组外节点不动。

QApplication 必须先于任何节点定义实例化（offscreen）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6.QtWidgets import QApplication

from gif_node_studio.nodes.backdrop import EditableBackdropNode
from gif_node_studio.nodes.export_nodes import IconComposeNode
from gif_node_studio.nodes.input_nodes import BlankSequenceNode
from gif_node_studio.ui.hotkeys.hotkey_functions import layout_graph_smart

pytestmark = pytest.mark.decision("151")  # 智能布局 v2（已归档，v3 另起）


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    return app


@pytest.fixture()
def graph(qt_app):
    from NodeGraphQt import NodeGraph

    g = NodeGraph()
    factory = g.node_factory
    factory.clear_registered_nodes()
    g.register_node(EditableBackdropNode, alias="Backdrop")
    for cls in (BlankSequenceNode, IconComposeNode):
        g.register_node(cls)
    return g


def _build_ico_fan(graph):
    """7 空白序列 → ICO 合成（端口 256..16）+ 背景框包裹。"""
    ports = [256, 128, 64, 48, 32, 24, 16]
    sources = [
        graph.create_node(BlankSequenceNode.type_, name=f"源{i}", pos=[i * 120, i * 70])
        for i in range(7)
    ]
    icon = graph.create_node(IconComposeNode.type_, name="ICO 合成")
    for src, port in zip(sources, ports):
        src.outputs()["序列图片"].connect_to(icon.inputs()[str(port)])
    backdrop = graph.create_node(EditableBackdropNode.type_, name="背景")
    backdrop.wrap_nodes(sources + [icon])
    return sources, icon, backdrop


def _assert_inside(backdrop, nodes, label: str = "") -> None:
    bx, by = backdrop.x_pos(), backdrop.y_pos()
    bw, bh = backdrop.view.width, backdrop.view.height
    for n in nodes:
        assert (
            bx - 1e-6 <= n.x_pos()
            and by - 1e-6 <= n.y_pos()
            and n.x_pos() + n.view.width <= bx + bw + 1e-6
            and n.y_pos() + n.view.height <= by + bh + 1e-6
        ), f"{label}: {n.name} 逃出背景框 ({n.x_pos()},{n.y_pos()}) vs 框({bx},{by},{bw}x{bh})"


def _select_only(graph, nodes):
    """选中指定节点（view 级；connect_to 会选中目标节点，须先清空）。"""
    graph.clear_selection()
    for n in nodes:
        n.view.setSelected(True)


def test_smart_layout_full_graph(qt_app, graph):
    """未选中 → 布局全部：7 输入同列、方向保持、背景框重设且成员在内。"""
    sources, icon, backdrop = _build_ico_fan(graph)
    alln = sources + [icon]
    before = {n.id: (n.x_pos(), n.y_pos()) for n in alln}

    layout_graph_smart(graph)

    # 布局确实生效
    assert any(n.x_pos() != before[n.id][0] for n in alln), "布局未改变任何位置"
    # 7 直连输入同列
    xs = {round(n.x_pos()) for n in sources}
    assert len(xs) == 1, f"7 输入应同列扇入: {xs}"
    # 方向：输入在终点左侧
    assert all(n.x_pos() < icon.x_pos() for n in sources)
    # 背景框重设后成员仍在框内（新方案：set_pos + set_property width/height）
    _assert_inside(backdrop, alln, "full")


def test_smart_layout_undo_roundtrip(qt_app, graph):
    """单撤销宏：一次 graph.undo() 恢复位置与框尺寸。"""
    sources, icon, backdrop = _build_ico_fan(graph)
    alln = sources + [icon]
    before = {n.id: (n.x_pos(), n.y_pos()) for n in alln}
    bw_before, bh_before = backdrop.view.width, backdrop.view.height

    layout_graph_smart(graph)
    assert any(n.x_pos() != before[n.id][0] for n in alln)

    graph.undo_stack().undo()
    for n in alln:
        assert (n.x_pos(), n.y_pos()) == before[n.id], f"{n.name} 撤销未还原"
    assert abs(backdrop.view.width - bw_before) < 1e-6, "背景框宽度未随撤销还原"
    assert abs(backdrop.view.height - bh_before) < 1e-6, "背景框高度未随撤销还原"


def test_smart_layout_scope_selected_only(qt_app, graph):
    """选中 ≥2 → 只动选中集；组外游离节点不动。"""
    a0 = graph.create_node(BlankSequenceNode.type_, name="a0", pos=[0, 0])
    a1 = graph.create_node(BlankSequenceNode.type_, name="a1", pos=[50, 300])
    icon = graph.create_node(IconComposeNode.type_, name="ico")
    a0.outputs()["序列图片"].connect_to(icon.inputs()["256"])
    a1.outputs()["序列图片"].connect_to(icon.inputs()["128"])
    free = graph.create_node(BlankSequenceNode.type_, name="游离", pos=[900, 900])
    free_before = (free.x_pos(), free.y_pos())

    _select_only(graph, [a0, a1])
    layout_graph_smart(graph)

    assert (free.x_pos(), free.y_pos()) == free_before, "游离节点不应被移动"
    assert a0.x_pos() == a1.x_pos(), "选中集应被整理"


def test_smart_layout_backdrop_closure(qt_app, graph):
    """选中组内节点 → 闭包扩展到整组（含未选中组内成员）；组外节点不动。"""
    a = graph.create_node(BlankSequenceNode.type_, name="a", pos=[100, 100])
    b = graph.create_node(BlankSequenceNode.type_, name="b", pos=[600, 400])
    icon = graph.create_node(IconComposeNode.type_, name="ico")
    a.outputs()["序列图片"].connect_to(icon.inputs()["256"])
    b.outputs()["序列图片"].connect_to(icon.inputs()["128"])
    backdrop = graph.create_node(EditableBackdropNode.type_, name="背景")
    backdrop.wrap_nodes([a, b, icon])
    free = graph.create_node(BlankSequenceNode.type_, name="游离", pos=[1200, 1200])
    free_before = (free.x_pos(), free.y_pos())

    # 只选中 a 与 icon（组内 2 项）→ 闭包应把整组（含未选中的 b）纳入
    _select_only(graph, [a, icon])
    layout_graph_smart(graph)

    assert (free.x_pos(), free.y_pos()) == free_before, "组外节点不应被移动"
    # 闭包生效：b（未选中但同组）参与布局 —— 与 a 同为 icon 直连输入，同列
    assert round(a.x_pos(), 3) == round(b.x_pos(), 3), f"组内未选中成员 b 未参与布局: a={a.x_pos()} b={b.x_pos()}"
    _assert_inside(backdrop, [a, b, icon], "closure")


def test_smart_layout_logo_preset_end_to_end(qt_app):
    """端到端：logo.json 全量反序列化 → 智能布局（用户实测路径的离屏镜像）。

    断言：不抛异常、ICO 合成 7 直连输入同列且在其左侧、背景框重设后
    成员均在框内。
    """
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.registry import NODE_CLASSES

    g = NodeGraph()
    factory = g.node_factory
    factory.clear_registered_nodes()
    g.register_node(EditableBackdropNode, alias="Backdrop")
    g.register_nodes(NODE_CLASSES)
    preset = Path(__file__).resolve().parent.parent / "src" / "gif_node_studio" / "node_presets" / "logo.json"
    data = json.loads(preset.read_text(encoding="utf-8"))
    g.deserialize_session(data, clear_session=True)

    layout_graph_smart(g)

    # ICO 合成 7 直连输入全部严格位于其左侧（扇入带，2026-08 修订）
    icon = next(n for n in g.all_nodes() if n.name() == "ICO 合成")
    inputs = [cp.node() for port in icon.input_ports() for cp in port.connected_ports()]
    assert len(inputs) == 7, f"ICO 合成 应有 7 直连输入: {len(inputs)}"
    assert all(n.x_pos() < icon.x_pos() for n in inputs), "输入应全部在终点左侧"
    xs = {round(n.x_pos()) for n in inputs}
    assert len(xs) <= 3, f"7 输入应为扇入带（≤3 列）: {xs}"

    # 背景框重设后成员均在框内（含嵌套）
    backs = [n for n in g.all_nodes() if isinstance(n, EditableBackdropNode)]
    assert len(backs) == 10
    for b in backs:
        bx, by = b.x_pos(), b.y_pos()
        bw, bh = b.view.width, b.view.height
        for m in b.nodes():
            if isinstance(m, EditableBackdropNode):
                continue
            assert (
                bx - 1e-6 <= m.x_pos()
                and by - 1e-6 <= m.y_pos()
                and m.x_pos() + m.view.width <= bx + bw + 1e-6
                and m.y_pos() + m.view.height <= by + bh + 1e-6
            ), f"{m.name} 逃出背景框 {b.name}"
