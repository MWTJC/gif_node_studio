"""Tab 检索框回车创建「背景框」报错修复（ADR-0203）。

背景：背景框不在 NODE_CLASSES（不是 StudioNode），鼠标点库按钮走 create_backdrop()；
检索框 Enter（_submit_library_active）却按普通节点走 create_node("backdrop") /
_create_node_connected → definition_by_kind / node_class_by_kind 查不到 → 抛错
（多选/单选/空选都可能触发）。修复：kind == "backdrop" 一律走 create_backdrop()，
与鼠标点击完全一致（有选中节点则覆盖其范围，否则画布中央；不参与自动连线）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtGui
from NodeGraphQt import BackdropNode

from gif_node_studio.nodes.node_base import StudioNode

pytestmark = pytest.mark.decision("203")


def _press_enter(window, modifiers=QtCore.Qt.KeyboardModifier.NoModifier):
    event = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Return, modifiers)
    window.library_filter.keyPressEvent(event)


def _studio_nodes(window):
    return [n for n in window.graph.all_nodes() if isinstance(n, StudioNode)]


def _backdrops(window):
    return [n for n in window.graph.all_nodes() if isinstance(n, BackdropNode)]


def _covers(backdrop, node) -> bool:
    bx, by = backdrop.x_pos(), backdrop.y_pos()
    bw, bh = backdrop.view.width, backdrop.view.height
    return (
        bx <= node.x_pos()
        and by <= node.y_pos()
        and node.x_pos() + node.view.width <= bx + bw + 1e-6
        and node.y_pos() + node.view.height <= by + bh + 1e-6
    )


def _search_backdrop(window):
    window.library_filter.setText("背景框")
    button = window._hovered_button
    assert button is not None and button.definition.kind == "backdrop"


@pytest.mark.parametrize("modifiers", [QtCore.Qt.KeyboardModifier.NoModifier, QtCore.Qt.KeyboardModifier.ShiftModifier])
def test_enter_with_two_selected_creates_backdrop_covering_selection(make_window, modifiers):
    window = make_window()
    a = window.create_node("blank_sequence")
    b = window.create_node("blank_sequence")
    b.set_property("pos", [a.x_pos() + 400.0, a.y_pos() + 300.0], push_undo=False)

    from gif_node_studio.ui.session_import import select_nodes_view_only

    select_nodes_view_only(window.graph, [a, b])
    _search_backdrop(window)
    _press_enter(window, modifiers)  # 修复前此处抛 NodeClassError/KeyError

    backdrops = _backdrops(window)
    assert len(backdrops) == 1
    assert _covers(backdrops[0], a) and _covers(backdrops[0], b)
    assert len(_studio_nodes(window)) == 2


def test_enter_with_single_selected_matches_click_behavior(make_window):
    window = make_window()
    node = window.create_node("blank_sequence")
    from gif_node_studio.ui.session_import import select_nodes_view_only

    select_nodes_view_only(window.graph, [node])
    _search_backdrop(window)
    _press_enter(window)

    backdrops = _backdrops(window)
    assert len(backdrops) == 1
    assert _covers(backdrops[0], node)
    # 背景框不参与自动连线：节点的输出端口没有被接到任何背景框
    assert not backdrops[0].inputs()
    assert not backdrops[0].outputs()


def test_enter_with_no_selection_creates_default_backdrop(make_window):
    window = make_window()
    window.graph.clear_selection()
    _search_backdrop(window)
    _press_enter(window)
    assert len(_backdrops(window)) == 1
