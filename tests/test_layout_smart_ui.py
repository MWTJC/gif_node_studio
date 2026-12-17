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


@pytest.fixture(autouse=True)
def _v2_backend(monkeypatch):
    """本模块锁 v2 后端：它守护的是 v2 的语义契约（ADR-0151）。

    ELK 后端（ADR-0152）有独立的 UI 用例 ``test_layout_elk_ui.py``；默认后端
    由 ``GIF_NS_LAYOUT`` 选择（elk），这里显式压回 v2 才能继续验证 v2 契约。
    """
    monkeypatch.setenv("GIF_NS_LAYOUT", "v2")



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


@pytest.mark.decision("163")
def test_smart_layout_clears_selection_and_lays_out_whole_graph(qt_app, graph):
    """残留选中不再触发隐式局部布局：入口清选、恒全图、清选不占撤销命令（ADR-0163）。"""
    a0 = graph.create_node(BlankSequenceNode.type_, name="a0", pos=[0, 0])
    a1 = graph.create_node(BlankSequenceNode.type_, name="a1", pos=[50, 300])
    icon = graph.create_node(IconComposeNode.type_, name="ico")
    a0.outputs()["序列图片"].connect_to(icon.inputs()["256"])
    a1.outputs()["序列图片"].connect_to(icon.inputs()["128"])
    free = graph.create_node(BlankSequenceNode.type_, name="游离", pos=[900, 900])
    free_before = (free.x_pos(), free.y_pos())

    _select_only(graph, [a0, a1])  # 选中 2 个（旧规则会只布局选中集，游离节点不动）
    stack = graph.undo_stack()
    before_pos = (stack.count(), stack.index())
    layout_graph_smart(graph)

    assert (free.x_pos(), free.y_pos()) != free_before, "布局应恒为全图：未选中的游离节点也要参与"
    assert graph.selected_nodes() == [], "布局前应清空全部选择"
    assert (stack.count(), stack.index())[0] == before_pos[0] + 1, "只能新增 1 条智能布局撤销命令"
    assert stack.command(stack.index() - 1).text() == "智能布局", "撤销宏内不应混入选中命令"


@pytest.mark.decision("163")
def test_smart_layout_with_selection_lays_out_group_and_outside(qt_app, graph):
    """选中组内节点仍布局全图（组内未选中成员 + 组外节点都参与），背景框重设包住成员。"""
    a = graph.create_node(BlankSequenceNode.type_, name="a", pos=[100, 100])
    b = graph.create_node(BlankSequenceNode.type_, name="b", pos=[600, 400])
    icon = graph.create_node(IconComposeNode.type_, name="ico")
    a.outputs()["序列图片"].connect_to(icon.inputs()["256"])
    b.outputs()["序列图片"].connect_to(icon.inputs()["128"])
    backdrop = graph.create_node(EditableBackdropNode.type_, name="背景")
    backdrop.wrap_nodes([a, b, icon])
    free = graph.create_node(BlankSequenceNode.type_, name="游离", pos=[1200, 1200])
    free_before = (free.x_pos(), free.y_pos())

    _select_only(graph, [a, icon])
    layout_graph_smart(graph)

    assert (free.x_pos(), free.y_pos()) != free_before, "组外节点应参与全图布局"
    assert round(a.x_pos(), 3) == round(b.x_pos(), 3), "未选中的组内成员 b 也应参与布局（同列）"
    _assert_inside(backdrop, [a, b, icon], "whole-graph")
    assert graph.selected_nodes() == [], "布局前应清空全部选择"


@pytest.mark.decision("163")
def test_layout_up_down_ignore_selection(qt_app, graph):
    """上游/下游自动布局入口同样清选、恒全图（三入口对选中的敏感度一致，ADR-0163）。"""
    from gif_node_studio.ui.hotkeys.hotkey_functions import layout_graph_down, layout_graph_up

    a = graph.create_node(BlankSequenceNode.type_, name="a", pos=[0, 0])
    b = graph.create_node(BlankSequenceNode.type_, name="b", pos=[500, 100])
    graph.create_node(IconComposeNode.type_, name="ico", pos=[1200, 900])
    # 无连线也满足本用例只验证「入口清选 + 不依赖选中集」
    _select_only(graph, [a, b])
    layout_graph_down(graph)
    assert graph.selected_nodes() == [], "layout_graph_down 应先清空选择"

    _select_only(graph, [a, b])
    layout_graph_up(graph)
    assert graph.selected_nodes() == [], "layout_graph_up 应先清空选择"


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

# ---------------------------------------------------------------------------
# 回归：背景框删除 / 空背景框布局 / 意外报错弹窗（用户实测 2026-11-12）
# ---------------------------------------------------------------------------


def test_downstream_skips_portless_backdrop(qt_app, graph):
    """删除背景框：``_downstream`` 不得对无端口节点调 connected_output_nodes。

    实测故障：删除背景框抛 ``AttributeError: 'BackdropNode' object has no
    attribute 'connected_output_nodes'``（logs/app.log 2026-11-12 13:57），
    用户表现为「背景框删不掉」。
    """
    from gif_node_studio.ui.ui import _ancestors, _downstream

    a = graph.create_node(BlankSequenceNode.type_, name="a", pos=[0, 0])
    icon = graph.create_node(IconComposeNode.type_, name="ico", pos=[400, 0])
    a.outputs()["序列图片"].connect_to(icon.inputs()["256"])
    backdrop = graph.create_node(EditableBackdropNode.type_, name="空框")
    backdrop.wrap_nodes([a, icon])

    # 背景框本身：不连边 → 遍历结果只有它自己，且不抛异常
    assert [n.id for n in _downstream(backdrop)] == [backdrop.id]
    assert [n.id for n in _ancestors(backdrop)] == [backdrop.id]
    # 普通节点的下游遍历仍然有效（回归保护）
    assert {n.id for n in _downstream(a)} == {a.id, icon.id}
    assert [n.id for n in _ancestors(icon)] == [a.id, icon.id]


def test_smart_layout_with_empty_backdrop(qt_app, graph):
    """存在空背景框时智能布局仍然成功，且空框保留尺寸、不吞掉普通节点。

    用户裁定：空背景框的期望行为是「当作一个未连接的节点布置」。
    """
    src = graph.create_node(BlankSequenceNode.type_, name="源", pos=[0, 0])
    icon = graph.create_node(IconComposeNode.type_, name="ICO 合成", pos=[400, 0])
    src.outputs()["序列图片"].connect_to(icon.inputs()["256"])
    empty = graph.create_node(EditableBackdropNode.type_, name="空背景框", pos=[0, 700])
    empty.set_property("width", 360)
    empty.set_property("height", 240)

    layout_graph_smart(graph)  # 不应抛异常

    assert empty.view.width >= 119 and empty.view.height >= 79, "空背景框应保留自身尺寸"
    assert src.x_pos() < icon.x_pos(), "普通节点仍按数据流方向排布"


def test_guard_action_reports_unexpected_error(qt_app, monkeypatch):
    """动作兜底：未预期异常 → 记日志 + 调 report_exception（弹窗通道），不抛出。"""
    from gif_node_studio.ui import error_report

    calls = []
    monkeypatch.setattr(error_report, "report_exception", lambda exc, **kw: calls.append((exc, kw)) or True)

    def _boom(*_args, **_kwargs):
        raise RuntimeError("测试用异常")

    guarded = error_report.guard_action(_boom, label="演示动作", key="demo.action")
    assert guarded() is None, "动作异常应被兜住并返回 None"
    assert calls and isinstance(calls[0][0], RuntimeError)
    assert "演示动作" in calls[0][1].get("context", "")
