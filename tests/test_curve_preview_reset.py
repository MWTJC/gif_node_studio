"""曲线画布增强（ADR-0183）：右键菜单转派、重置键、首帧处理后效果底图（实时 LUT）。

- ParameterPanel.contextMenuEvent 按位置转派最深子控件：曲线画布收到右键菜单事件并
  accept → 不再冒泡到画布右键菜单（QGraphicsProxyWidget 原本只发给面板根控件）；
- 「重置」按钮/`reset()`：回到默认恒等曲线并发 changed；
- `set_image`（data_source=first_frame 接线）：底图 = 上游首帧，按当前曲线实时套 LUT
  生成「处理后效果图」，独立于节点执行系统；无底图时回退纯色背景；
- CurvesNode 的 CurveParam 声明 data_source="first_frame"，panel.show_preview 把源图喂进控件。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PIL import Image

from PySide6 import QtCore, QtGui

pytestmark = pytest.mark.decision("183")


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


def test_curves_node_requests_first_frame_source(qt_app):
    from gif_node_studio.nodes.process_nodes import CurvesNode

    node = CurvesNode()
    curve_param = next(p for p in node.definition.params if p.name == "curve")
    assert curve_param.data_source == "first_frame"
    assert "first_frame" in node.panel.takeover_data_sources()


def test_panel_context_menu_forwards_to_curve_widget(make_window):
    window = make_window()
    node = window.create_node("curves")
    panel = node.panel
    widget = panel.widgets["curve"]
    calls: list[bool] = []
    original = widget.contextMenuEvent

    def _spy(event):
        calls.append(True)
        original(event)

    widget.contextMenuEvent = _spy  # 绑在实例上，供转派调用
    center = widget.rect().center()
    pos = widget.mapTo(panel, center)
    event = QtGui.QContextMenuEvent(
        QtGui.QContextMenuEvent.Reason.Mouse, pos, widget.mapToGlobal(center)
    )
    panel.contextMenuEvent(event)
    assert calls, "右键菜单事件应被转派到曲线画布"
    assert event.isAccepted(), "曲线画布消费右键菜单后，面板必须吞掉事件（不冒泡到画布菜单）"


def test_curve_reset_button_restores_identity(qt_app):
    widget = _curve_widget(qt_app)
    events: list[str] = []
    widget.changed.connect(lambda: events.append("changed"))
    widget.set_values({"curve": [[0.0, 0.0], [0.3, 0.7], [0.6, 0.2], [1.0, 1.0]]})
    assert len(widget.values()["curve"]) == 4
    assert widget._reset_button.text() == "重置"
    widget._reset_button.click()
    assert widget.values() == {"curve": [[0.0, 0.0], [1.0, 1.0]]}
    assert events == ["changed"]


def test_curve_background_preview_follows_lut(qt_app, tmp_path):
    widget = _curve_widget(qt_app)
    assert widget.processed_array() is None  # 无底图 → 纯色背景

    # 构造 200×200 全 128 灰源图（处理后像素可断言）
    source = tmp_path / "frame.png"
    Image.new("RGB", (200, 200), (128, 128, 128)).save(source)
    widget.set_image(str(source))
    identity = widget.processed_array()
    assert identity is not None and int(identity[100, 100, 0]) == 128

    widget.set_values({"curve": [[0.0, 0.0], [0.5, 0.75], [1.0, 1.0]]})
    processed = widget.processed_array()
    assert abs(int(processed[100, 100, 0]) - 192) <= 1  # 128 → ≈192（实时套当前 LUT）

    widget.reset()
    assert int(widget.processed_array()[100, 100, 0]) == 128  # 重置后回到恒等

    widget.set_image(None)
    assert widget.processed_array() is None


def test_panel_show_preview_feeds_curve_widget(make_window, tmp_path):
    window = make_window()
    node = window.create_node("curves")
    widget = node.panel.widgets["curve"]
    source = tmp_path / "frame.png"
    Image.new("RGB", (64, 64), (10, 20, 30)).save(source)
    node.panel.show_preview(str(source))
    assert widget._image_array is not None
