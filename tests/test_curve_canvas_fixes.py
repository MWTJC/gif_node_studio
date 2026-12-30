"""曲线画布/画布右键修订（ADR-0184）：右键不弹节点菜单、重置键移左上、Alpha 棋盘格底图。

- 右键落在节点内嵌组件上：`StudioViewer.contextMenuEvent` 不弹 NodeGraphQt 节点/画布菜单，
  改把事件转派给光标下最深子控件（曲线画布 accept → 静默删点）；
- 「重置」按钮移到画布左上角（右上角是节点状态角标/端口区，原位置遮住不可达）；
- 底图按 Alpha 合成到棋盘格：抠像上游（超级键等）抠掉的区域显示棋盘格而不是原色。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PIL import Image

from PySide6 import QtCore, QtGui

pytestmark = pytest.mark.decision("184")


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


def test_reset_button_moved_to_top_left(qt_app):
    widget = _curve_widget(qt_app)
    button = widget._reset_button
    assert (button.x(), button.y()) == (4, 4)
    assert button.geometry().right() < widget.SIZE // 2  # 不再占右上角（状态角标/端口区）


def test_preview_composites_alpha_over_checker(qt_app, tmp_path):
    widget = _curve_widget(qt_app)
    # 模拟超级键输出：左半不透明灰 100，右半透明（RGB 仍是原色 255,0,0）
    array = np.zeros((200, 200, 4), dtype=np.uint8)
    array[:, :100] = (100, 100, 100, 255)
    array[:, 100:] = (255, 0, 0, 0)
    source = tmp_path / "keyed.png"
    Image.fromarray(array, "RGBA").save(source)
    widget.set_image(str(source))

    processed = widget.processed_array()
    assert processed is not None
    assert int(processed[50, 50, 0]) == 100  # 不透明区按曲线（恒等）
    # 透明区显示棋盘格（DARK.checker: #232323 / #181818），不是隐藏的红色
    r, g, b = (int(v) for v in processed[50, 150])
    assert (r, g, b) in ((0x23, 0x23, 0x23), (0x18, 0x18, 0x18))
    # 提亮曲线只改变不透明区（按后端同一 LUT），透明区仍是棋盘格
    from gif_node_studio.media.backend_sequence import curves_lut

    points = [[0.0, 0.0], [0.5, 0.75], [1.0, 1.0]]
    widget.set_values({"curve": points})
    boosted = widget.processed_array()
    expected = int(curves_lut(points)[100])
    assert expected > 100
    assert int(boosted[50, 50, 0]) == expected
    assert tuple(int(v) for v in boosted[50, 150]) in ((0x23, 0x23, 0x23), (0x18, 0x18, 0x18))


def test_viewer_context_menu_skips_nodegraphqt_for_embedded_widget(make_window, monkeypatch):
    from NodeGraphQt.widgets.viewer import NodeViewer

    window = make_window()
    node = window.create_node("curves")
    widget = node.panel.widgets["curve"]
    viewer = window.graph.viewer()

    assert viewer._belongs_to_studio_panel(widget) is True
    assert viewer._belongs_to_studio_panel(node.panel.window()) is True
    assert viewer._belongs_to_studio_panel(viewer) is False

    # 直接注入 widget：命中内嵌面板 → 转派给曲线画布、不调库的 contextMenuEvent
    seen_curve: list[bool] = []
    seen_viewer: list[bool] = []
    widget.contextMenuEvent = lambda event: (seen_curve.append(True), event.accept())
    monkeypatch.setattr(NodeViewer, "contextMenuEvent", lambda self, event: seen_viewer.append(True))
    monkeypatch.setattr(viewer, "_embedded_context_target", lambda gp, widget=None: widget_under_cursor[0])
    widget_under_cursor = [widget]

    global_pos = widget.mapToGlobal(widget.rect().center())
    event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse, QtCore.QPoint(1, 1), global_pos)
    viewer.contextMenuEvent(event)
    assert seen_curve == [True]
    assert seen_viewer == []
    assert event.isAccepted()

    # 光标在画布空白处（非内嵌面板）→ 回落库的 contextMenuEvent
    widget_under_cursor[0] = None
    event2 = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Reason.Mouse, QtCore.QPoint(1, 1), global_pos)
    viewer.contextMenuEvent(event2)
    assert seen_viewer == [True]
