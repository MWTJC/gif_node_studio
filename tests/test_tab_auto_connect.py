"""检索框回车添加节点：自动连接唯一焦点节点（ADR-0186）。

- 纯函数 pick_auto_connection：唯一匹配输出 + 首个匹配输入；多输出/类型不符/无输入 → None；
- UI：Enter（同 Shift 区别）→ 新建节点 + 单步撤销宏（创建+连线）+ 右侧落位 + ensureVisible +
  状态栏提示；新节点自动成为焦点（可接龙）；无焦点/多焦点/多输出源 → 不连线。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui

from gif_node_studio.nodes.registry import definition_by_kind
from gif_node_studio.ui.auto_connect import pick_auto_connection
from gif_node_studio.ui.session_import import select_nodes_view_only

pytestmark = pytest.mark.decision("186")


def test_pick_auto_connection_rules(qt_app):
    # 单输出 SEQUENCE → 单输入 SEQUENCE
    assert pick_auto_connection(definition_by_kind("blank_sequence"), definition_by_kind("levels")) == (
        "序列图片", "序列图片",
    )
    # 新节点多输入：取声明顺序第一个匹配输入（序列叠加：序列A / 叠加物）
    assert pick_auto_connection(definition_by_kind("blank_sequence"), definition_by_kind("sequence_overlay")) == (
        "序列图片", "序列A",
    )
    # 源多输出同类型（剃刀 段A/段B）→ 语义不明，不连
    assert pick_auto_connection(definition_by_kind("sequence_razor"), definition_by_kind("levels")) is None
    # 新节点无输入（输入类节点）→ 不连
    assert pick_auto_connection(definition_by_kind("blank_sequence"), definition_by_kind("gif_input")) is None
    # 类型不符（数值 → 序列）→ 不连
    assert pick_auto_connection(definition_by_kind("number_constant"), definition_by_kind("levels")) is None


def _press_enter(window, modifiers=QtCore.Qt.KeyboardModifier.NoModifier):
    event = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Return, modifiers)
    window.library_filter.keyPressEvent(event)


def _studio_nodes(window):
    from gif_node_studio.nodes.node_base import StudioNode

    return [n for n in window.graph.all_nodes() if isinstance(n, StudioNode)]


def test_enter_auto_connects_and_places_right_with_single_undo(make_window):
    window = make_window()
    source = window.create_node("blank_sequence")
    select_nodes_view_only(window.graph, [source])
    window.library_filter.setText("色阶")
    assert window._hovered_button is not None and window._hovered_button.definition.kind == "levels"

    calls: list[tuple] = []
    viewer = window.graph.viewer()
    original_ensure = viewer.ensureVisible
    viewer.ensureVisible = lambda *args, **kwargs: calls.append(args)
    undo_before = window.graph.undo_stack().count()
    _press_enter(window)

    nodes = _studio_nodes(window)
    assert len(nodes) == 2
    new_node = next(n for n in nodes if n is not source)
    assert new_node.definition.kind == "levels"
    # 已连线（新节点输入端口有连接）
    assert new_node.inputs()["序列图片"].connected_ports()
    # 落位在焦点节点右侧
    assert new_node.x_pos() > source.x_pos() + source.view.boundingRect().width() - 1
    # 视野跟随新节点
    assert calls, "应调用 ensureVisible 让视野跟到新节点"
    # 单步撤销：创建 + 连线 同属一个撤销宏
    assert window.graph.undo_stack().count() == undo_before + 1
    # 新节点成为焦点（接龙）
    assert window.graph.selected_nodes() == [new_node]
    window.graph.undo_stack().undo()
    assert [n for n in _studio_nodes(window)] == [source]
    viewer.ensureVisible = original_ensure


def test_shift_enter_adds_without_connection(make_window):
    window = make_window()
    source = window.create_node("blank_sequence")
    select_nodes_view_only(window.graph, [source])
    window.library_filter.setText("色阶")
    _press_enter(window, QtCore.Qt.KeyboardModifier.ShiftModifier)

    nodes = _studio_nodes(window)
    assert len(nodes) == 2
    new_node = next(n for n in nodes if n is not source)
    assert not new_node.inputs()["序列图片"].connected_ports()


def test_no_or_multiple_focus_or_ambiguous_ports_skip_connection(make_window):
    window = make_window()

    # 没有选中节点 → 不连
    window.graph.clear_selection()
    window.library_filter.setText("色阶")
    _press_enter(window)
    assert not any(n.inputs()["序列图片"].connected_ports() for n in _studio_nodes(window))

    # 多个焦点节点 → 不连
    window2 = make_window()
    a = window2.create_node("blank_sequence")
    b = window2.create_node("blank_sequence")
    select_nodes_view_only(window2.graph, [a, b])
    window2.library_filter.setText("色阶")
    _press_enter(window2)
    levels = next(n for n in _studio_nodes(window2) if n.definition.kind == "levels")
    assert not levels.inputs()["序列图片"].connected_ports()

    # 源多输出（剃刀 段A/段B）→ 不连
    window3 = make_window()
    razor = window3.create_node("sequence_razor")
    select_nodes_view_only(window3.graph, [razor])
    window3.library_filter.setText("色阶")
    _press_enter(window3)
    levels3 = next(n for n in _studio_nodes(window3) if n.definition.kind == "levels")
    assert not levels3.inputs()["序列图片"].connected_ports()

    # 端口类型不符（数值常数 → 色阶）→ 不连
    window4 = make_window()
    number = window4.create_node("number_constant")
    select_nodes_view_only(window4.graph, [number])
    window4.library_filter.setText("色阶")
    _press_enter(window4)
    levels4 = next(n for n in _studio_nodes(window4) if n.definition.kind == "levels")
    assert not levels4.inputs()["序列图片"].connected_ports()
