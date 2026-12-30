"""曲线端点自由移动（对齐 PS）+ 内嵌组件右键菜单 app 级拦截（ADR-0185）。

- 端点 x 可往内/往外拖（只保持严格递增与 0..1）；区间外按端点 y 裁切（curves_lut）；
- 右键菜单在 app 级 eventFilter 先判内嵌组件：无论事件落到子控件、面板还是画布
  view，只要光标下属于节点面板 → 转派给最深子控件并吞掉（不弹节点/画布菜单）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest

from PySide6 import QtCore, QtGui

pytestmark = pytest.mark.decision("185")


class _MouseEvent:
    def __init__(self, x, y, button):
        self._pos = (x, y)
        self._button = button
        self._accepted = False

    def position(self):
        return QtCore.QPointF(*self._pos)

    def button(self):
        return self._button

    def accept(self):
        self._accepted = True

    def isAccepted(self):
        return self._accepted


def _curve_widget(qt_app):
    from gif_node_studio.nodes.curve_editor import CurveEditorWidget, make_curve_editor
    from gif_node_studio.nodes.definitions import CurveParam

    param = CurveParam(
        "curve", "曲线",
        default=((0.0, 0.0), (1.0, 1.0)),
        owned=("curve",),
        data_source="first_frame",
        widget_factory=make_curve_editor,
    )
    return CurveEditorWidget(param)


def test_endpoints_can_move_in_x_like_photoshop(qt_app):
    widget = _curve_widget(qt_app)
    span = type(widget).SIZE - 2 * type(widget).PAD
    left = QtCore.Qt.MouseButton.LeftButton

    def to_px(point):
        return (
            type(widget).PAD + point[0] * span,
            type(widget).SIZE - type(widget).PAD - point[1] * span,
        )

    # 拖 (0,0) 端点往右：x 不再被钉死 0
    widget.mousePressEvent(_MouseEvent(*to_px((0.0, 0.0)), left))
    widget.mouseMoveEvent(_MouseEvent(*to_px((0.25, 0.10)), left))
    widget.mouseReleaseEvent(_MouseEvent(*to_px((0.25, 0.10)), left))
    points = widget.values()["curve"]
    assert points[0] == pytest.approx([0.25, 0.10], abs=0.02)
    assert points[-1] == pytest.approx([1.0, 1.0], abs=1e-6)

    # 拖 (1,1) 端点往左
    widget.mousePressEvent(_MouseEvent(*to_px((1.0, 1.0)), left))
    widget.mouseMoveEvent(_MouseEvent(*to_px((0.80, 0.90)), left))
    widget.mouseReleaseEvent(_MouseEvent(*to_px((0.80, 0.90)), left))
    points = widget.values()["curve"]
    assert points[-1] == pytest.approx([0.80, 0.90], abs=0.02)

    # 端点不能越过相邻点（严格递增保持）
    widget.mousePressEvent(_MouseEvent(*to_px((0.80, 0.90)), left))
    widget.mouseMoveEvent(_MouseEvent(*to_px((0.0, 0.9)), left))
    widget.mouseReleaseEvent(_MouseEvent(*to_px((0.0, 0.9)), left))
    points = widget.values()["curve"]
    assert points[-1][0] > points[0][0]


def test_event_filter_swallows_context_menu_on_embedded_panel(make_window):
    window = make_window()
    node = window.create_node("curves")
    widget = node.panel.widgets["curve"]
    calls: list[bool] = []
    widget.contextMenuEvent = lambda event: (calls.append(True), event.accept())

    center = widget.rect().center()
    event = QtGui.QContextMenuEvent(
        QtGui.QContextMenuEvent.Reason.Mouse, center, widget.mapToGlobal(center)
    )
    handled = window.eventFilter(widget, event)
    assert handled is True
    assert calls == [True]
    assert event.isAccepted()

    # 画布 view 收到同一位置的右键（widgetAt 路径）也应被拦截
    calls.clear()
    viewer = window.graph.viewer()
    event2 = QtGui.QContextMenuEvent(
        QtGui.QContextMenuEvent.Reason.Mouse, QtCore.QPoint(1, 1), widget.mapToGlobal(center)
    )
    original_widget_at = QtWidgets_widget_at = None
    from PySide6 import QtWidgets

    original_widget_at = QtWidgets.QApplication.widgetAt
    QtWidgets.QApplication.widgetAt = staticmethod(lambda pos: widget)
    try:
        handled2 = window.eventFilter(viewer, event2)
    finally:
        QtWidgets.QApplication.widgetAt = original_widget_at
    assert handled2 is True
    assert calls == [True]

    # 画布空白处（widget 为 view、widgetAt 不属面板）→ 不拦截（走库菜单）
    from PySide6 import QtWidgets as _QtWidgets

    event3 = QtGui.QContextMenuEvent(
        QtGui.QContextMenuEvent.Reason.Mouse, QtCore.QPoint(1, 1), QtCore.QPoint(5, 5)
    )
    original_widget_at = _QtWidgets.QApplication.widgetAt
    _QtWidgets.QApplication.widgetAt = staticmethod(lambda pos: None)
    try:
        handled3 = window.eventFilter(viewer, event3)
    finally:
        _QtWidgets.QApplication.widgetAt = original_widget_at
    assert handled3 is False
