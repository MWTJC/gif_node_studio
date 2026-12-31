"""用户反馈修订（ADR-0182）：Tab 报错 / 提示文本 / 列表抖动 / 曲线画布 / 点击组件选中节点。

- `_focus_library_search` 接受菜单命令透传的 graph 实参（原本无参数 → TypeError）；
- 检索框占位文本保持「输入关键字过滤节点」；
- 库按钮两态样式几何一致（激活高亮不再改变按钮高度 → 滑过列表不抖动）；
- 曲线画布：右键不冒泡到画布菜单（contextMenuEvent 被吞）、双击加点、
  加点立即 changed（无需跑节点才刷新）、LUT 改为 GIMP 式三次贝塞尔；
- 点击任意节点内嵌组件（参数控件 / 接管控件）→ 画布选中态切换到该节点，
  且不往撤销栈写记录（view 级选择）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui

pytestmark = pytest.mark.decision("182")


def test_focus_library_search_accepts_graph_argument(make_window):
    """菜单命令会以 graph 为实参调用 handler：必须能吃下多余位置参数。"""
    window = make_window()
    window.library_filter.setText("开闭")
    window._focus_library_search(window.graph)  # 不抛 TypeError
    assert window.library_filter.selectedText() == "开闭"


def test_library_placeholder_unchanged(make_window):
    window = make_window()
    assert window.library_filter.placeholderText() == "输入关键字过滤节点"


def test_library_button_highlight_does_not_change_geometry(make_window):
    """激活高亮前后按钮 sizeHint 不变（两态同一套几何 → 列表不抖动）。

    样式在 56aa486 改回原生观感：不再给两态写 border / padding，只保留
    text-align 与高亮背景色——因此断言改为「两态都不含 border/padding 这类会影响
    尺寸的属性，且 sizeHint 前后一致」，不再钉具体边框字符串。
    """
    window = make_window()
    button = window.node_category_buttons[next(iter(window.node_category_buttons))][0]
    before = button.sizeHint()
    button.set_search_active(True)
    active = button.sizeHint()
    button.set_search_active(False)
    restored = button.sizeHint()
    assert before == active == restored
    for style in (button._base_style, button._active_style):
        assert "border" not in style and "padding" not in style
    assert "text-align: left" in button._base_style
    assert "background-color" in button._active_style


class _MouseEvent:
    def __init__(self, x, y, button):
        self._pos = (x, y)
        self._button = button

    def position(self):
        return QtCore.QPointF(*self._pos)

    def button(self):
        return self._button

    def accept(self):
        self._accepted = True

    def ignore(self):
        pass

    def isAccepted(self):
        return getattr(self, "_accepted", False)


def _curve_widget(qt_app):
    from gif_node_studio.nodes.curve_editor import CurveEditorWidget, make_curve_editor
    from gif_node_studio.nodes.definitions import CurveParam

    param = CurveParam(
        "curve", "曲线", default=((0.0, 0.0), (1.0, 1.0)), owned=("curve",), widget_factory=make_curve_editor
    )
    return CurveEditorWidget(param)


def test_curve_editor_context_menu_swallowed_and_double_click_adds(qt_app):
    widget = _curve_widget(qt_app)
    events: list[str] = []
    widget.changed.connect(lambda: events.append("changed"))
    left = QtCore.Qt.MouseButton.LeftButton
    span = type(widget).SIZE - 2 * type(widget).PAD
    px = type(widget).PAD + 0.4 * span
    py = type(widget).SIZE - type(widget).PAD - 0.6 * span

    widget.mouseDoubleClickEvent(_MouseEvent(px, py, left))
    assert events == ["changed"]  # 双击即刻加点并通知参数变化
    assert len(widget.values()["curve"]) == 3

    context_event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse, QtCore.QPoint(5, 5))
    widget.contextMenuEvent(context_event)
    assert context_event.isAccepted()


def test_clicking_panel_child_selects_node_without_undo_entries(make_window):
    window = make_window()
    node = window.create_node("morph_clean")
    assert node is not None
    assert node.panel.property("studio_node_id") == node.id
    # 先选中另一个节点（若有），验证点击面板后切过来
    other = window.create_node("gaussian_blur")
    for candidate in window.graph.all_nodes():
        if hasattr(candidate, "view"):
            candidate.view.setSelected(False)
    undo_before = window.graph.undo_stack().count()

    child = node.panel.findChild(type(window.library_filter)) or node.panel
    event = QtGui.QMouseEvent(
        QtCore.QEvent.Type.MouseButtonPress,
        QtCore.QPointF(1.0, 1.0),
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    window.eventFilter(child, event)
    assert node in window.graph.selected_nodes()
    assert other not in window.graph.selected_nodes()
    assert window._selected_node is node
    assert window.graph.undo_stack().count() == undo_before  # view 级选择：不写撤销栈
