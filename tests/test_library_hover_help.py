"""节点库悬停与帮助栏刷新（ADR-0210）。

- 鼠标在节点库内从 A 按钮滑到 B 按钮（期间会先收到 A 的 hover_left）时，当前项
  必须保持在库内按钮上：不得瞬间回落到画布已选中节点（否则说明面板在「列表节点」
  与「选中节点」之间反复快速切换）。
- 光标真的滑出节点库后，才清当前项并回落到画布选中节点 / 默认文案。
- 画布上反复点同一节点（多次 _refresh_help）不重建帮助栏配图控件（见
  tests/test_help_media.py 的同 kind 复用用例）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.nodes.definitions import NodeCategory

pytestmark = pytest.mark.decision("210")


def _expand_all(window):
    if window._all_library_categories_collapsed():
        window._on_library_collapse_all_clicked()


def _two_buttons(window):
    _expand_all(window)
    category = next(iter(NodeCategory))
    return window.node_category_buttons[category][:2]


def test_leave_inside_library_keeps_current_button(make_window, monkeypatch):
    window = make_window()
    first, second = _two_buttons(window)
    monkeypatch.setattr(window, "_library_contains_cursor", lambda: True)

    window._on_library_hover(first)
    assert window._hovered_button is first
    assert window.help.title.text() == first.definition.title

    # 从 A 滑向 B：A 先发 hover_left，此时光标仍在库内 → 当前项保持、不回落到选中节点
    window._on_library_leave()
    assert window._hovered_button is first
    assert window.help.title.text() == first.definition.title

    window._on_library_hover(second)
    window._on_library_leave()
    assert window._hovered_button is second
    assert window.help.title.text() == second.definition.title


def test_leave_outside_library_clears_and_falls_back_to_selected(make_window, monkeypatch):
    window = make_window()
    first, _second = _two_buttons(window)
    node = window.create_node("high_pass")  # 新建即选中，说明面板跟随它
    assert window._selected_node is node

    window._on_library_hover(first)
    assert window.help.title.text() == first.definition.title

    monkeypatch.setattr(window, "_library_contains_cursor", lambda: False)
    window._on_library_leave()
    assert window._hovered_button is None
    assert window.help.title.text() == node.definition.title
    assert node.definition.title != first.definition.title


def test_library_contains_cursor_uses_global_cursor_and_dock_rect(make_window):
    """_library_contains_cursor 是纯几何判定：光标在停靠面板矩形内为真。"""
    window = make_window()
    dock = window.node_library_dock
    dock.show()
    assert window._library_contains_cursor() in (True, False)  # 不依赖窗口是否已布局
    # 把光标放到停靠面板中心 → 判真；放到画布视口中心 → 判假
    from PySide6 import QtCore, QtGui

    dock_center = dock.mapToGlobal(dock.rect().center())
    QtGui.QCursor.setPos(dock_center)
    assert window._library_contains_cursor() is True
    viewer_center = window.graph.viewer().mapToGlobal(window.graph.viewer().rect().center())
    QtGui.QCursor.setPos(viewer_center)
    assert window._library_contains_cursor() is False
    QtGui.QCursor.setPos(QtCore.QPoint(0, 0))
