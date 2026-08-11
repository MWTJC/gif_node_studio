"""可视化裁剪（CropOverlayWidget）与裁剪节点面板集成测试。

- 坐标映射纯函数：图像等比适配矩形、控件↔归一化互转、归一化→像素裁剪矩形。
- 拖拽交互（QTest 模拟鼠标）：拖动四条边/角/整体平移、越界钳制（左<右、上<下）、
  空手势不产生 changed、未命中不开启手势。
- 面板集成：crop_overlay 模式不再生成滑条；values/set_values 百分比重换；
  结果缩略图随源图+参数实时生成；拖拽经面板 changed 转发、手势信号转发。
- MainWindow 集成：整个拖拽手势折叠为一条撤销记录；空手势不产生撤销条目；
  裁剪节点预览路径返回「未应用本节点裁剪」的上游源图。
"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6 import QtCore, QtGui, QtWidgets


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


def make_window(tmp_path):
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    return MainWindow(
        workspace=str(tmp_path / "workspace"),
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )


def make_source_image(tmp_path, size=(400, 300), color=(60, 120, 180)) -> str:
    path = tmp_path / "source.png"
    Image.new("RGB", size, color).save(path)
    return str(path)


def wpt(nx, ny, fitted):
    """归一化坐标 → 控件整数坐标（QTest 需要 QPoint）。"""
    from anime_gif_node_studio.node_base import CropOverlayWidget

    point = CropOverlayWidget.normalized_to_widget(nx, ny, fitted)
    return QtCore.QPoint(round(point.x()), round(point.y()))


# ----------------------------------------------------------------------
# 坐标映射纯函数
# ----------------------------------------------------------------------


def test_fitted_rect_keeps_aspect_and_centers():
    from anime_gif_node_studio.node_base import CropOverlayWidget

    # 横图：200x200 框内 → 200x150，垂直居中
    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))
    assert (fitted.x(), fitted.y(), fitted.width(), fitted.height()) == pytest.approx((0.0, 25.0, 200.0, 150.0))
    # 竖图：水平居中
    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(300, 600))
    assert (fitted.x(), fitted.y(), fitted.width(), fitted.height()) == pytest.approx((50.0, 0.0, 100.0, 200.0))
    # 空尺寸安全
    assert CropOverlayWidget.fitted_rect(QtCore.QSize(0, 0), QtCore.QSize(400, 300)).isEmpty()


def test_widget_normalized_roundtrip_and_clamp():
    from anime_gif_node_studio.node_base import CropOverlayWidget

    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))
    point = CropOverlayWidget.normalized_to_widget(0.25, 0.75, fitted)
    nx, ny = CropOverlayWidget.widget_to_normalized(point, fitted)
    assert (nx, ny) == pytest.approx((0.25, 0.75))
    # 越界钳制到 0~1
    assert CropOverlayWidget.widget_to_normalized(QtCore.QPointF(-10, 999), fitted) == (0.0, 1.0)


def test_crop_rect_pixels_and_degenerate_guard():
    from anime_gif_node_studio.node_base import CropOverlayWidget

    rect = CropOverlayWidget.crop_rect({"left": 0.1, "top": 0.2, "right": 0.6, "bottom": 0.8}, QtCore.QSize(100, 50))
    assert (rect.x(), rect.y(), rect.width(), rect.height()) == (10, 10, 50, 30)
    # 非法（右<=左）时强制至少 1px
    rect = CropOverlayWidget.crop_rect({"left": 0.9, "top": 0.1, "right": 0.5, "bottom": 0.2}, QtCore.QSize(100, 50))
    assert rect.width() >= 1 and rect.height() >= 1
    assert rect.x() + rect.width() <= 100


# ----------------------------------------------------------------------
# 拖拽交互
# ----------------------------------------------------------------------


def make_overlay(qapp):
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = CropOverlayWidget()
    widget.show()
    return widget


def send_mouse(widget, event_type, pos, button=QtCore.Qt.MouseButton.LeftButton,
               buttons=QtCore.Qt.MouseButton.LeftButton):
    """同步投递鼠标事件（QApplication.sendEvent，不经事件队列）。

    用 QTest 注入鼠标事件在 pytest-qt teardown 的 processEvents 阶段触发
    Windows 原生 access violation（offscreen 平台实测）；sendEvent 直接
    同步分发到 widget.event()，无排队、无悬空事件，测试稳定。
    """
    from PySide6.QtGui import QMouseEvent

    point = QtCore.QPointF(pos)
    event = QMouseEvent(
        event_type, point, point, button, buttons, QtCore.Qt.KeyboardModifier.NoModifier
    )
    QtWidgets.QApplication.sendEvent(widget, event)


def press(widget, pos):
    send_mouse(widget, QtCore.QEvent.Type.MouseButtonPress, pos)


def move(widget, pos):
    send_mouse(widget, QtCore.QEvent.Type.MouseMove, pos)


def release(widget, pos):
    send_mouse(widget, QtCore.QEvent.Type.MouseButtonRelease, pos,
               buttons=QtCore.Qt.MouseButton.NoButton)


def cleanup_overlay(qapp, widget):
    widget.close()
    widget.deleteLater()
    qapp.processEvents()


def test_drag_right_edge_updates_value(qapp, tmp_path):
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = make_overlay(qapp)
    widget.set_image(make_source_image(tmp_path))
    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))
    received = []
    begin = []
    end = []
    widget.values_changed.connect(lambda values: received.append(dict(values)))
    widget.gesture_begin.connect(lambda: begin.append(1))
    widget.gesture_end.connect(lambda: end.append(1))

    press(widget, wpt(1.0, 0.5, fitted))
    move(widget, wpt(0.6, 0.5, fitted))
    release(widget, wpt(0.6, 0.5, fitted))

    assert begin == [1] and end == [1]
    assert received, "拖拽应发出 values_changed"
    assert received[-1]["right"] == pytest.approx(0.6, abs=0.01)
    assert received[-1]["left"] == 0.0
    cleanup_overlay(qapp, widget)


def test_drag_corner_updates_both_edges(qapp, tmp_path):
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = make_overlay(qapp)
    widget.set_image(make_source_image(tmp_path))
    widget.set_values({"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9})
    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))

    press(widget, wpt(0.1, 0.1, fitted))
    move(widget, wpt(0.3, 0.4, fitted))
    release(widget, wpt(0.3, 0.4, fitted))

    values = widget.values()
    assert values["left"] == pytest.approx(0.3, abs=0.01)
    assert values["top"] == pytest.approx(0.4, abs=0.01)
    assert values["right"] == pytest.approx(0.9)
    cleanup_overlay(qapp, widget)


def test_drag_clamps_left_below_right(qapp, tmp_path):
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = make_overlay(qapp)
    widget.set_image(make_source_image(tmp_path))
    widget.set_values({"left": 0.4, "top": 0.2, "right": 0.6, "bottom": 0.8})
    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))
    min_w = widget._min_span()[0]

    press(widget, wpt(0.4, 0.5, fitted))
    move(widget, wpt(0.9, 0.5, fitted))
    release(widget, wpt(0.9, 0.5, fitted))

    values = widget.values()
    assert values["left"] <= values["right"] - min_w + 1e-9, values
    cleanup_overlay(qapp, widget)


def test_drag_move_preserves_span(qapp, tmp_path):
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = make_overlay(qapp)
    widget.set_image(make_source_image(tmp_path))
    widget.set_values({"left": 0.4, "top": 0.4, "right": 0.6, "bottom": 0.6})
    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))
    before = widget.values()

    press(widget, wpt(0.5, 0.5, fitted))
    move(widget, wpt(0.2, 0.3, fitted))
    release(widget, wpt(0.2, 0.3, fitted))

    after = widget.values()
    assert after["right"] - after["left"] == pytest.approx(before["right"] - before["left"], abs=0.01)
    assert after["bottom"] - after["top"] == pytest.approx(before["bottom"] - before["top"], abs=0.01)
    assert after["left"] < before["left"] and after["top"] < before["top"]
    cleanup_overlay(qapp, widget)


def test_empty_gesture_no_values_changed(qapp, tmp_path):
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = make_overlay(qapp)
    widget.set_image(make_source_image(tmp_path))
    widget.set_values({"left": 0.2, "top": 0.2, "right": 0.8, "bottom": 0.8})  # 缩小裁剪区，留出框外区域
    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))
    received = []
    begin = []
    end = []
    widget.values_changed.connect(lambda values: received.append(dict(values)))
    widget.gesture_begin.connect(lambda: begin.append(1))
    widget.gesture_end.connect(lambda: end.append(1))

    # 按下框内不拖动 → 手势开始/结束但无 changed
    press(widget, wpt(0.5, 0.5, fitted))
    release(widget, wpt(0.5, 0.5, fitted))
    assert begin == [1] and end == [1]
    assert not received

    # 按下框外（未命中任何边/框内）→ 不开启手势
    press(widget, wpt(0.05, 0.05, fitted))
    move(widget, wpt(0.1, 0.1, fitted))
    release(widget, wpt(0.1, 0.1, fitted))
    assert len(begin) == 1, "框外按下不应开启手势"
    cleanup_overlay(qapp, widget)


def test_no_image_no_gesture(qapp):
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = make_overlay(qapp)
    received = []
    widget.values_changed.connect(lambda values: received.append(dict(values)))
    press(widget, QtCore.QPoint(100, 100))
    release(widget, QtCore.QPoint(100, 100))
    assert not received
    cleanup_overlay(qapp, widget)


def test_overlay_paint_event_renders_image_and_red_lines(qapp, tmp_path):
    """真正触发 paintEvent（widget.grab → render → paintEvent）。

    回归保护：`QPainter.drawPixmap` 的 PySide6 重载是
    `(QRectF, QPixmap, sourceRect)` 三参版本——两参 `(QRectF, QPixmap)`
    不存在，曾导致运行节点时 paintEvent 抛 TypeError（offscreen 下
    QTest 交互测试不触发绘制，只有 grab 能覆盖此路径）。
    """
    from anime_gif_node_studio.node_base import CropOverlayWidget

    widget = make_overlay(qapp)
    widget.set_image(make_source_image(tmp_path))
    widget.set_values({"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9})
    pixmap = widget.grab()
    assert pixmap.size() == QtCore.QSize(200, 200)
    image = pixmap.toImage()
    # 源图为 RGB(60,120,180)，400x300 适配 200x150 居中 y=25：图像区域中心应接近源图色
    color = image.pixelColor(100, 100)
    assert (color.red(), color.green(), color.blue()) == (60, 120, 180), color.name()
    # 红框右边线（right=0.9 → x=180）处应命中红色裁剪线
    edge = image.pixelColor(180, 100)
    assert (edge.red(), edge.green(), edge.blue()) == (255, 77, 77), edge.name()
    # 无图分支：渲染背景色且不抛异常
    widget.set_image(None)
    blank = widget.grab()
    assert blank.toImage().pixelColor(100, 100).name() == "#14161a"
    cleanup_overlay(qapp, widget)


# ----------------------------------------------------------------------
# 裁剪节点面板集成
# ----------------------------------------------------------------------


def make_crop_node():
    from anime_gif_node_studio.nodes import CropNode

    return CropNode()


def test_crop_panel_is_overlay_mode_no_sliders(qapp):
    node = make_crop_node()
    panel = node.panel
    assert panel._crop_overlay
    assert not any(name in panel.widgets for name in ("left", "top", "right", "bottom")), \
        "crop_overlay 模式不应生成裁剪参数的滑条行"
    assert hasattr(panel, "crop_overlay") and hasattr(panel, "result_preview") and hasattr(panel, "crop_readout")
    assert panel.values() == {"left": 0.0, "top": 0.0, "right": 100.0, "bottom": 100.0}


def test_crop_panel_values_set_values_percent_roundtrip(qapp):
    node = make_crop_node()
    panel = node.panel
    panel.set_values({"left": 12.5, "top": 3.0, "right": 88.0, "bottom": 97.0})
    values = panel.values()
    assert values == {"left": 12.5, "top": 3.0, "right": 88.0, "bottom": 97.0}
    assert panel.crop_overlay.values()["left"] == pytest.approx(0.125)
    assert "12.5%" in panel.crop_readout.text() and "97.0%" in panel.crop_readout.text()


def test_crop_panel_preview_and_result_thumb(qapp, tmp_path):
    node = make_crop_node()
    panel = node.panel
    source = make_source_image(tmp_path, size=(400, 300))
    panel.show_preview(source)
    assert panel.crop_overlay.has_image()
    pixmap = panel.result_preview.pixmap()
    assert pixmap is not None and not pixmap.isNull(), "结果缩略图应有图"
    assert pixmap.width() <= 96 and pixmap.height() <= 96
    # 缩小裁剪区 → 缩略图随之变化（不依赖运行）：400×300 半宽裁剪 → 200×300
    # （2:3 竖图）→ 96 框内等比缩放 → 64×96。
    panel.set_values({"left": 0.0, "top": 0.0, "right": 50.0, "bottom": 100.0})
    pixmap2 = panel.result_preview.pixmap()
    assert (pixmap2.width(), pixmap2.height()) == (64, 96), pixmap2.size()
    panel.release_preview()
    assert not panel.crop_overlay.has_image()


def test_crop_panel_drag_forwards_changed_and_gesture(qapp, tmp_path):
    node = make_crop_node()
    panel = node.panel
    panel.show_preview(make_source_image(tmp_path))
    from anime_gif_node_studio.node_base import CropOverlayWidget

    fitted = CropOverlayWidget.fitted_rect(QtCore.QSize(200, 200), QtCore.QSize(400, 300))
    changed = []
    begin = []
    end = []
    panel.changed.connect(lambda values: changed.append(dict(values)))
    panel.gesture_begin.connect(lambda: begin.append(1))
    panel.gesture_end.connect(lambda: end.append(1))

    press(panel.crop_overlay, wpt(1.0, 0.5, fitted))
    move(panel.crop_overlay, wpt(0.5, 0.5, fitted))
    release(panel.crop_overlay, wpt(0.5, 0.5, fitted))

    assert begin == [1] and end == [1]
    assert changed, "拖拽应经面板转发 changed（百分比）"
    assert changed[-1]["right"] == pytest.approx(50.0, abs=0.5)
    assert "50.0%" in panel.crop_readout.text()


# ----------------------------------------------------------------------
# MainWindow 集成：撤销折叠 + 预览路径
# ----------------------------------------------------------------------


def test_drag_gesture_folds_into_single_undo_step(qapp, tmp_path):
    window = make_window(tmp_path)
    node = window.create_node("crop")
    stack = window.graph.undo_stack()
    base = stack.count()
    panel = node.panel

    panel.gesture_begin.emit()
    panel.changed.emit({"left": 10.0, "top": 0.0, "right": 100.0, "bottom": 100.0})
    panel.changed.emit({"left": 20.0, "top": 5.0, "right": 100.0, "bottom": 100.0})
    panel.gesture_end.emit()

    assert stack.count() == base + 1, f"整个手势应折叠为一条撤销记录（实际 {stack.count() - base} 条）"
    assert node.get_property("left") == 20.0 and node.get_property("top") == 5.0

    stack.undo()
    assert node.get_property("left") == 0.0, "撤销应恢复拖拽前的左边界"
    assert node.get_property("top") == 0.0
    stack.redo()
    assert node.get_property("left") == 20.0, "重做应回到拖拽结束状态"


def test_empty_gesture_leaves_no_undo_entry(qapp, tmp_path):
    window = make_window(tmp_path)
    node = window.create_node("crop")
    stack = window.graph.undo_stack()
    base = stack.count()

    node.panel.gesture_begin.emit()
    node.panel.gesture_end.emit()
    assert stack.count() == base, "空手势（按下未拖动）不应产生撤销记录"


def test_slider_gesture_folds_undo(qapp, tmp_path):
    """滑条拖拽同样折叠为一条撤销（对既有滑条节点的拖拽事件优化）。"""
    window = make_window(tmp_path)
    node = window.create_node("brightness")  # 有滑条的节点
    panel = node.panel
    stack = window.graph.undo_stack()
    base = stack.count()
    slider_widget = panel.widgets["amount"]

    slider_widget.gesture_begin.emit()
    panel.changed.emit({"amount": 20.0})
    panel.changed.emit({"amount": 30.0})
    panel.changed.emit({"amount": 40.0})
    slider_widget.gesture_end.emit()
    assert stack.count() == base + 1, f"滑条拖拽应折叠为一条撤销记录（实际 {stack.count() - base} 条）"
    stack.undo()
    assert node.get_property("amount") == 0.0


def test_crop_preview_path_prefers_upstream_source(qapp, tmp_path):
    """裁剪节点预览路径：优先返回上游清单预览（未应用本节点裁剪），供 overlay 使用。"""
    from pathlib import Path

    from anime_gif_node_studio.domain import MediaKind, MediaManifest

    window = make_window(tmp_path)
    source = make_source_image(tmp_path)
    upstream = window.create_node("image_sequence_input")
    crop = window.create_node("crop")
    upstream.output_data = MediaManifest(
        kind=MediaKind.STATIC_SEQUENCE, sources=(source,), preview=source
    )
    upstream.output_ports()[0].connect_to(crop.input_ports()[0], push_undo=False)
    assert window.preview_path_for_node(crop) == Path(source)


def test_crop_preview_path_fallback_to_own_output(qapp, tmp_path):
    """未连接上游时回退到自身输出清单预览（与改造前行为一致）。"""
    from pathlib import Path

    from anime_gif_node_studio.domain import MediaKind, MediaManifest

    window = make_window(tmp_path)
    crop = window.create_node("crop")
    source = make_source_image(tmp_path)
    crop.output_data = MediaManifest(
        kind=MediaKind.STATIC_SEQUENCE, sources=(source,), preview=source
    )
    assert window.preview_path_for_node(crop) == Path(source)
