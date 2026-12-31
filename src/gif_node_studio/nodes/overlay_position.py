"""序列叠加可视化定位：基础序列首帧上摆放叠加物首帧，拖拽调整中心偏移（百分比参数接管）。

``OverlayPositionWidget`` 是交互画布：先按缩放策略摆出叠加物（与后端
``_scale_to_canvas`` 同语义），再按 ``offset_x/offset_y`` 平移；鼠标按住叠加物
拖动即改中心偏移（百分比，±100，按画布宽/高计）。

``OverlayPositionPanel`` 是接管面板（ADR-0109 / ADR-0198）：容器内嵌画布 + 数值
只读，并联动缩放策略下拉（``OverlayPositionParam.linked``），作为接管控件直接
在节点 params 中声明使用。
"""

from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.color_tokens import DARK
from .definitions import ChoiceParam


class OverlayPositionWidget(QtWidgets.QWidget):
    """叠加物交互定位画布（固定 SIZE×SIZE，适配显示）。

    - 底图 = 序列A 首帧（画布坐标基准），叠加物 = 叠加物首帧；
    - 摆放语义镜像后端：``stretch`` 铺满 / ``fill`` 保比覆盖（居中裁剪）/
      ``fit`` 保比容纳（居中）/ ``none`` 原尺寸（相对画布像素 1:1，超出居中裁剪）；
    - 偏移单位 = 画布宽/高的百分比（正 X 向右、正 Y 向下，±100 钳制），
      绘制时把整张「叠加层画布」平移后裁到画布内（与后端一致）；
    - 信号：拖拽实时 ``values_changed``；手势起止 ``gesture_begin/gesture_end``。
    """

    values_changed = QtCore.Signal(dict)
    gesture_begin = QtCore.Signal()
    gesture_end = QtCore.Signal()
    geometry_changed = QtCore.Signal()

    SIZE = 200  # 固定边长（与 ParameterPanel.PREVIEW_SIZE 一致）
    MIN_OFFSET = -100.0
    MAX_OFFSET = 100.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setMouseTracking(True)
        self._base: QtGui.QPixmap | None = None
        self._overlay: QtGui.QPixmap | None = None
        self._strategy = "fit"
        self._offsets = {"offset_x": 0.0, "offset_y": 0.0}
        self._drag_start: tuple[QtCore.QPointF, dict] | None = None

    # ------------------------------------------------------------------
    # 坐标映射（纯函数，便于无事件测试）
    # ------------------------------------------------------------------

    @staticmethod
    def fitted_rect(widget_size: QtCore.QSize, image_size: QtCore.QSize) -> QtCore.QRectF:
        """图像等比适配到控件内的绘制区域（KeepAspectRatio、居中）。"""
        if widget_size.isEmpty() or image_size.isEmpty():
            return QtCore.QRectF()
        scale = min(
            widget_size.width() / image_size.width(),
            widget_size.height() / image_size.height(),
        )
        width = image_size.width() * scale
        height = image_size.height() * scale
        return QtCore.QRectF(
            (widget_size.width() - width) / 2.0,
            (widget_size.height() - height) / 2.0,
            width,
            height,
        )

    @staticmethod
    def clamp_offset(value: float) -> float:
        return max(OverlayPositionWidget.MIN_OFFSET, min(OverlayPositionWidget.MAX_OFFSET, float(value)))

    # ------------------------------------------------------------------
    # 状态读写
    # ------------------------------------------------------------------

    def set_images(self, base: str | Path | None, overlay: str | Path | None) -> None:
        """设置底图（A 首帧）与叠加物（B 首帧）；None 清空对应图。"""
        self._base = self._load(base)
        self._overlay = self._load(overlay)
        self.update()

    @staticmethod
    def _load(path: str | Path | None) -> QtGui.QPixmap | None:
        if not path:
            return None
        pixmap = QtGui.QPixmap(str(path))
        return pixmap if not pixmap.isNull() else None

    def set_strategy(self, strategy: str) -> None:
        """设置缩放策略机器键（stretch/fill/fit/none），只重绘。"""
        if strategy and strategy != self._strategy:
            self._strategy = strategy
            self.update()

    def strategy(self) -> str:
        return self._strategy

    def has_images(self) -> bool:
        return self._base is not None

    def values(self) -> dict[str, float]:
        return dict(self._offsets)

    def set_values(self, values: dict) -> None:
        """程序化设置偏移百分比（钳制 ±100；不发 values_changed）。"""
        clamped = {}
        for key in ("offset_x", "offset_y"):
            if key in values:
                try:
                    clamped[key] = round(self.clamp_offset(values[key]), 2)
                except (TypeError, ValueError):
                    continue
        if clamped and clamped != self._offsets:
            self._offsets.update(clamped)
            self.update()

    # ------------------------------------------------------------------
    # 摆放计算
    # ------------------------------------------------------------------

    def canvas_rect(self) -> QtCore.QRectF:
        """画布（基础序列首帧）在控件内的显示矩形。"""
        if self._base is None:
            return QtCore.QRectF()
        return self.fitted_rect(self.size(), self._base.size())

    def placement_rect(self) -> QtCore.QRectF:
        """叠加物内容在控件内的显示矩形（未加偏移、未按画布裁剪）。"""
        canvas = self.canvas_rect()
        if canvas.isEmpty() or self._overlay is None or self._base is None:
            return QtCore.QRectF()
        base_w, base_h = self._base.width(), self._base.height()
        ov_w, ov_h = self._overlay.width(), self._overlay.height()
        if base_w <= 0 or base_h <= 0 or ov_w <= 0 or ov_h <= 0:
            return QtCore.QRectF()
        k = canvas.width() / base_w  # 画布像素 → 控件单位
        center = canvas.center()
        if self._strategy == "stretch":
            return QtCore.QRectF(canvas)
        if self._strategy == "fill":
            scale = max(base_w / ov_w, base_h / ov_h)
            width, height = ov_w * scale * k, ov_h * scale * k
        elif self._strategy == "none":
            box_w, box_h = min(ov_w, base_w), min(ov_h, base_h)
            width, height = box_w * k, box_h * k
        else:  # fit
            scale = min(base_w / ov_w, base_h / ov_h)
            width, height = ov_w * scale * k, ov_h * scale * k
        return QtCore.QRectF(
            center.x() - width / 2.0, center.y() - height / 2.0, width, height
        )

    def offset_pixels(self) -> tuple[float, float]:
        """当前偏移换算成控件像素（dx, dy）。"""
        canvas = self.canvas_rect()
        if canvas.isEmpty():
            return 0.0, 0.0
        return (
            self._offsets["offset_x"] / 100.0 * canvas.width(),
            self._offsets["offset_y"] / 100.0 * canvas.height(),
        )

    def _translated_placement(self) -> QtCore.QRectF:
        rect = self.placement_rect()
        if rect.isEmpty():
            return rect
        dx, dy = self.offset_pixels()
        return rect.translated(dx, dy)

    def _hit_inside_overlay(self, pos: QtCore.QPointF) -> bool:
        if not self.has_images() or self._overlay is None:
            return False
        canvas = self.canvas_rect()
        rect = self._translated_placement().intersected(canvas)
        return not rect.isEmpty() and rect.contains(pos)

    # ------------------------------------------------------------------
    # 鼠标与绘制
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        if not self._hit_inside_overlay(event.position()):
            self._drag_start = None
            return
        self._drag_start = (QtCore.QPointF(event.position()), dict(self._offsets))
        self.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        self.gesture_begin.emit()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is not None:
            start_pos, start_offsets = self._drag_start
            canvas = self.canvas_rect()
            if not canvas.isEmpty():
                dx = (event.position().x() - start_pos.x()) / canvas.width() * 100.0
                dy = (event.position().y() - start_pos.y()) / canvas.height() * 100.0
                new_offsets = {
                    "offset_x": round(self.clamp_offset(start_offsets["offset_x"] + dx), 2),
                    "offset_y": round(self.clamp_offset(start_offsets["offset_y"] + dy), 2),
                }
                if new_offsets != self._offsets:
                    self._offsets = new_offsets
                    self.update()
                    self.values_changed.emit(dict(new_offsets))
            event.accept()
            return
        self.setCursor(
            QtCore.Qt.CursorShape.SizeAllCursor
            if self._hit_inside_overlay(event.position())
            else QtCore.Qt.CursorShape.ArrowCursor
        )

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_start is None:
            return
        self._drag_start = None
        self.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
        self.gesture_end.emit()
        event.accept()

    def paintEvent(self, _event) -> None:
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor(DARK.bg))
        canvas = self.canvas_rect()
        if self._base is None or canvas.isEmpty():
            painter.setPen(QtGui.QColor(DARK.muted))
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "无预览")
            return
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(canvas, self._base, QtCore.QRectF(self._base.rect()))
        # 画布中心十字（0% 偏移基准）
        painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 70), 1, QtCore.Qt.PenStyle.DashLine))
        painter.drawLine(
            QtCore.QPointF(canvas.center().x(), canvas.top()),
            QtCore.QPointF(canvas.center().x(), canvas.bottom()),
        )
        painter.drawLine(
            QtCore.QPointF(canvas.left(), canvas.center().y()),
            QtCore.QPointF(canvas.right(), canvas.center().y()),
        )
        if self._overlay is None:
            return
        placement = self.placement_rect()
        if placement.isEmpty():
            return
        dx, dy = self.offset_pixels()
        painter.save()
        # 外裁：最终画布范围；内裁：叠加层画布先按策略裁剪进画布，再整体平移（与后端一致）。
        painter.setClipRect(canvas)
        painter.translate(dx, dy)
        painter.setClipRect(
            canvas.translated(-dx, -dy), QtCore.Qt.ClipOperation.IntersectClip
        )
        painter.drawPixmap(placement, self._overlay, QtCore.QRectF(self._overlay.rect()))
        painter.restore()
        # 叠加物边框（随偏移平移，裁到画布内显示）
        painter.save()
        painter.setClipRect(canvas)
        painter.setPen(QtGui.QPen(QtGui.QColor(DARK.danger), 2, QtCore.Qt.PenStyle.DashLine))
        painter.drawRect(placement.translated(dx, dy))
        painter.restore()


class OverlayPositionPanel(QtWidgets.QWidget):
    """序列叠加可视化定位接管面板（复合控件，ADR-0109）：画布 + 数值只读。

    接管控件契约：
    - ``changed`` —— 拖拽后发出（面板据此发 ``changed(values())``）；
    - ``values()`` / ``set_values(dict)`` —— 按参数名读写百分比（``offset_x/offset_y``）；
    - ``gesture_begin`` / ``gesture_end`` —— 拖拽手势（上层折叠为一条撤销记录）；
    - ``set_images(base, overlay)`` —— 喂入两个输入的首帧（``data_source="overlay_frames"``）；
    - ``release_content`` —— 清空底图/叠加物与只读；
    - ``refresh_dpr`` —— 定尺画布无需重建（保留契约位）。
    """

    changed = QtCore.Signal()
    gesture_begin = QtCore.Signal()
    gesture_end = QtCore.Signal()
    geometry_changed = QtCore.Signal()

    def __init__(self, panel=None, param=None):
        super().__init__(None)
        self._panel = panel
        self._param = param
        self.canvas = OverlayPositionWidget()
        self.canvas.values_changed.connect(self._on_values_changed)
        self.canvas.gesture_begin.connect(self.gesture_begin)
        self.canvas.gesture_end.connect(self.gesture_end)
        self.canvas.geometry_changed.connect(self.geometry_changed.emit)
        self.readout = QtWidgets.QLabel("中心偏移 X 0.0% · Y 0.0%")
        self.readout.setWordWrap(True)
        self.readout.setStyleSheet(f"color:{DARK.danger_soft};")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.canvas)
        layout.addWidget(self.readout)
        self._link_strategy(panel, param)
        self._refresh_readout()

    # --- 缩放策略联动（linked 参数常规行 → 画布摆放） ---

    def _link_strategy(self, panel, param) -> None:
        self._strategy_def = None
        if panel is None or param is None or not param.linked:
            return
        strategy_name = param.linked[0]
        for candidate in panel.definition.params:
            if candidate.name == strategy_name and isinstance(candidate, ChoiceParam):
                self._strategy_def = candidate
                break
        widget = panel.widgets.get(strategy_name)
        if widget is not None and hasattr(widget, "currentTextChanged"):
            widget.currentTextChanged.connect(self._on_strategy_changed)
            self._on_strategy_changed(widget.currentText())

    def _on_strategy_changed(self, label: str) -> None:
        if self._strategy_def is not None and self._strategy_def.options is not None:
            self.canvas.set_strategy(self._strategy_def.options.key_of(label))

    # --- 接管契约 ---

    def set_images(self, base, overlay) -> None:
        """喂入基础序列首帧与叠加物首帧（None 清空对应图）。"""
        self.canvas.set_images(base, overlay)
        self._refresh_readout()

    def values(self) -> dict:
        return dict(self.canvas.values())

    def set_values(self, values: dict) -> None:
        self.canvas.set_values(values)
        self._refresh_readout()

    def release_content(self) -> None:
        self.canvas.set_images(None, None)
        self._refresh_readout()

    def refresh_dpr(self, _dpr: float) -> None:
        """定尺画布（固定 200×200）无 1:1 重建需求，仅重绘。"""
        self.canvas.update()

    # --- 内部 ---

    def _on_values_changed(self, _values: dict) -> None:
        self._refresh_readout()
        self.changed.emit()

    def _refresh_readout(self) -> None:
        offsets = self.canvas.values()
        self.readout.setText(
            f"中心偏移 X {offsets['offset_x']:.1f}% · Y {offsets['offset_y']:.1f}%"
        )


def make_overlay_position_panel(panel, param):
    """``OverlayPositionParam`` 的控件工厂（供 ``TakeoverParam.widget_factory`` 引用）。"""
    return OverlayPositionPanel(panel, param)
