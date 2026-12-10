"""智能布局的 ELK 后端端到端（ADR-0152）：真实节点 + 真实端口坐标。

覆盖 v2 用例不覆盖的东西：
- 后端选择确实走到 ``core.elk_layout.layout_elk``（不是静默回退 v2）；
- 端口几何能从真实 view 采到，并让终点直连输入按端口定义序从 y 上排开；
- 背景框按新结果重设后成员仍在框内、单撤销宏可整体回退。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6.QtWidgets import QApplication

from gif_node_studio.nodes.backdrop import EditableBackdropNode
from gif_node_studio.nodes.export_nodes import IconComposeNode
from gif_node_studio.nodes.input_nodes import BlankSequenceNode
from gif_node_studio.ui.hotkeys import hotkey_functions as hf
from gif_node_studio.ui.hotkeys.hotkey_functions import layout_graph_smart

pytestmark = pytest.mark.decision("152")

PORTS = [256, 128, 64, 48, 32, 24, 16]


@pytest.fixture(autouse=True)
def _elk_backend(monkeypatch):
    monkeypatch.setenv("GIF_NS_LAYOUT", "elk")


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


def _build(graph):
    sources = [
        graph.create_node(BlankSequenceNode.type_, name=f"源{i}", pos=[i * 120, i * 70])
        for i in range(len(PORTS))
    ]
    icon = graph.create_node(IconComposeNode.type_, name="ICO 合成", pos=[900, 300])
    for src, port in zip(sources, PORTS):
        src.outputs()["序列图片"].connect_to(icon.inputs()[str(port)])
    backdrop = graph.create_node(EditableBackdropNode.type_, name="背景")
    backdrop.wrap_nodes(sources + [icon])
    return sources, icon, backdrop


def test_elk_backend_is_used_and_ports_ordered(graph, monkeypatch):
    calls: list[dict] = []
    real = hf._layout_graph_smart_elk

    def spy(kwargs):
        calls.append(kwargs)
        return real(kwargs)

    monkeypatch.setattr(hf, "_layout_graph_smart_elk", spy)

    sources, icon, backdrop = _build(graph)
    layout_graph_smart(graph)

    assert calls, "未走 ELK 后端（可能静默回退 v2）"
    offsets = calls[0]["port_offsets"]
    assert offsets, "端口几何为空：FIXED_POS 未生效，顶部基准会失效"
    ico_inputs = dict(offsets[icon.id]["inputs"])
    expected = [str(p) for p in (512, 256, 128, 64, 48, 32, 24, 16) if str(p) in ico_inputs]
    assert list(ico_inputs) == expected, f"ICO 输入端口顺序异常：{list(ico_inputs)}"

    # 直连输入同列，且 y 序 = 端口定义序（星形图，ELK 与 v2 一致性最强的用例）
    xs = {round(n.x_pos(), 1) for n in sources}
    assert len(xs) == 1, f"直连输入不同列：{sorted(xs)}"
    by_y = sorted(sources, key=lambda n: n.y_pos())
    assert [n.name() for n in by_y] == [f"源{i}" for i in range(len(PORTS))], (
        f"y 序 ≠ 端口定义序：{[n.name() for n in by_y]}"
    )
    assert icon.x_pos() > max(n.x_pos() for n in sources), "终点不在输入右侧"

    # 背景框重设后成员仍在框内
    bx, by = backdrop.x_pos(), backdrop.y_pos()
    for n in sources + [icon]:
        assert bx <= n.x_pos() and by <= n.y_pos()
        assert n.x_pos() + n.view.width <= bx + backdrop.view.width + 1e-6
        assert n.y_pos() + n.view.height <= by + backdrop.view.height + 1e-6


def test_layout_elk_under_qtasyncio_policy(qt_app):
    """QtAsyncio 常驻循环下调布局必须出结果（policy 不得污染 worker 线程）。

    回归：``QtAsyncio.run`` 会全局安装 ``QAsyncioEventLoopPolicy``，``asyncio.run``
    在 worker 线程造出的是 ``QAsyncioEventLoop``——没有 Qt 事件源驱动，
    ``run_until_complete`` 立刻停并抛 ``Event loop stopped before Future completed``
    （实测日志 2026-12-10 20:35，布局静默回退 v2）。布局必须自建非 Qt 循环。
    """
    from PySide6 import QtAsyncio

    from gif_node_studio.core import elk_layout
    from gif_node_studio.core.graph_layout import GraphNode

    nodes = [GraphNode("a", 265.0, 378.0), GraphNode("b", 265.0, 378.0)]
    result: dict = {}

    async def inside():
        result["pos"], _ = elk_layout.layout_elk(
            nodes, [("a", "b")], [], {"a": (0.0, 0.0), "b": (400.0, 0.0)}
        )

    QtAsyncio.run(inside(), keep_running=False)

    pos = result.get("pos") or {}
    assert set(pos) == {"a", "b"}, f"QtAsyncio 的循环里没拿到布局结果：{pos}"
    assert pos["a"][0] + nodes[0].width <= pos["b"][0], "方向违例（QtAsyncio 路径）"


def test_elk_layout_single_undo(graph):
    sources, icon, backdrop = _build(graph)
    before = {n.id: (n.x_pos(), n.y_pos()) for n in sources + [icon]}
    before_box = (backdrop.x_pos(), backdrop.y_pos(), backdrop.view.width, backdrop.view.height)

    layout_graph_smart(graph)
    after = {n.id: (n.x_pos(), n.y_pos()) for n in sources + [icon]}
    assert after != before, "布局没有移动任何节点"

    graph.undo_stack().undo()
    restored = {n.id: (n.x_pos(), n.y_pos()) for n in sources + [icon]}
    assert restored == before, "单次撤销未恢复全部节点位置"
    assert (backdrop.x_pos(), backdrop.y_pos(), backdrop.view.width, backdrop.view.height) == before_box, (
        "单次撤销未恢复背景框"
    )
