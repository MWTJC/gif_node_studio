"""曲线编辑画布（接管型参数控件，ADR-0181）。

值模型：归一化控制点列表 ``[[x, y], ...]``（0..1，x 严格递增、首尾 x 固定 0 与 1）。
交互：点击空白加点并拖动（双击同样加点）；拖控制点调整；右键控制点（非端点）删除；端点只能上下移动。
画布内底部有小字提示；右键菜单事件被控件吞掉、不冒泡到画布菜单。
控件契约：``values()`` / ``set_values(dict)`` / ``changed`` / ``gesture_begin`` / ``gesture_end``。
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets


def make_curve_editor(panel, param):
    """接管型控件工厂（ParameterPanel 调用）：返回曲线编辑画布。"""
    return CurveEditorWidget(param)


class CurveEditorWidget(QtWidgets.QWidget):
    """曲线编辑画布（200×200，占据预览区位置）。"""

    changed = QtCore.Signal()
    gesture_begin = QtCore.Signal()
    gesture_end = QtCore.Signal()

    SIZE = 200
    PAD = 10
    HIT_RADIUS = 9.0

    def __init__(self, param, parent=None):
        super().__init__(parent)
        self._param = param
        default = param.default or ((0.0, 0.0), (1.0, 1.0))
        self._points: list[list[float]] = [[float(x), float(y)] for x, y in default]
        self._drag_index: int | None = None
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor)

    # --- 控件契约 ---

    def values(self) -> dict:
        return {self._param.name: [[float(x), float(y)] for x, y in self._points]}

    def set_values(self, values: dict) -> None:
        points = values.get(self._param.name)
        if points:
            self._points = sorted(
                ([float(point[0]), float(point[1])] for point in points), key=lambda point: point[0]
            )
        self.update()

    # --- 坐标映射 ---

    def _to_widget(self, point) -> QtCore.QPointF:
        span = self.SIZE - 2 * self.PAD
        return QtCore.QPointF(self.PAD + point[0] * span, self.SIZE - self.PAD - point[1] * span)

    def _to_normalized(self, pos: QtCore.QPointF) -> tuple[float, float]:
        span = self.SIZE - 2 * self.PAD
        x = (pos.x() - self.PAD) / span
        y = (self.SIZE - self.PAD - pos.y()) / span
        return min(1.0, max(0.0, x)), min(1.0, max(0.0, y))

    def _nearest_index(self, pos: QtCore.QPointF) -> int | None:
        best_index, best_distance = None, self.HIT_RADIUS
        for index, point in enumerate(self._points):
            delta = self._to_widget(point) - pos
            distance = (delta.x() ** 2 + delta.y() ** 2) ** 0.5
            if distance <= best_distance:
                best_index, best_distance = index, distance
        return best_index

    # --- 绘制 ---

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor("#2b2f36"))
        span = self.SIZE - 2 * self.PAD
        grid_pen = QtGui.QPen(QtGui.QColor("#3c424c"))
        painter.setPen(grid_pen)
        for step in range(5):
            offset = self.PAD + span * step / 4.0
            painter.drawLine(QtCore.QPointF(offset, self.PAD), QtCore.QPointF(offset, self.SIZE - self.PAD))
            painter.drawLine(QtCore.QPointF(self.PAD, offset), QtCore.QPointF(self.SIZE - self.PAD, offset))
        # 恒等参考线（对角线）
        ref_pen = QtGui.QPen(QtGui.QColor("#4a5563"))
        ref_pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        painter.setPen(ref_pen)
        painter.drawLine(
            self._to_widget((0.0, 0.0)), self._to_widget((1.0, 1.0))
        )
        # 曲线：采样 128 段画折线（与后端同一 LUT 函数 curves_lut）
        curve_pen = QtGui.QPen(QtGui.QColor("#8ab4f8"))
        curve_pen.setWidthF(2.0)
        painter.setPen(curve_pen)
        lut = self._sample_curve(128)
        polyline = QtGui.QPolygonF(
            [self._to_widget((index / 127.0, float(lut[index]))) for index in range(128)]
        )
        painter.drawPolyline(polyline)
        # 操作提示（底部小字）
        hint_pen = QtGui.QPen(QtGui.QColor("#9aa0aa"))
        painter.setPen(hint_pen)
        hint_font = painter.font()
        hint_font.setPointSizeF(max(6.0, hint_font.pointSizeF() - 2.0))
        painter.setFont(hint_font)
        painter.drawText(
            QtCore.QRectF(0, self.SIZE - self.PAD + 1, self.SIZE, self.PAD - 1),
            QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignVCenter,
            "点击加点 · 拖动改形 · 右键删点",
        )
        # 控制点
        painter.setPen(QtGui.QPen(QtGui.QColor("#e8eaed")))
        painter.setBrush(QtGui.QBrush(QtGui.QColor("#8ab4f8")))
        for point in self._points:
            painter.drawEllipse(self._to_widget(point), 4.0, 4.0)

    def _sample_curve(self, count: int) -> list[float]:
        from ..media.backend_sequence import curves_lut

        try:
            lut = curves_lut(self._points)
        except ValueError:
            return [index / (count - 1) for index in range(count)]
        return [float(lut[int(round(index / (count - 1) * 255))]) / 255.0 for index in range(count)]

    # --- 交互 ---

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        if event.button() == QtCore.Qt.MouseButton.RightButton:
            index = self._nearest_index(pos)
            if index is not None and 0 < index < len(self._points) - 1:
                del self._points[index]
                self.update()
                self.changed.emit()
            event.accept()
            return
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        index = self._nearest_index(pos)
        if index is None:
            x, y = self._to_normalized(pos)
            if x <= 0.0 or x >= 1.0:
                event.accept()
                return
            self._points.append([x, y])
            self._points.sort(key=lambda point: point[0])
            index = next(i for i, point in enumerate(self._points) if point[0] == x and point[1] == y)
            # 新增点立即重绘并通知参数变化（原先只在拖动时 update/changed →
            # 单击/双击加点后看不到点、要跑一次节点才刷新，ADR-0182）。
            self.update()
            self.changed.emit()
        self._drag_index = index
        self.gesture_begin.emit()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        """双击 = 加点（与单击同逻辑；双击的第二下是 DblClick 事件而非 Press）。"""
        self.mousePressEvent(event)

    def contextMenuEvent(self, event) -> None:
        """吞掉右键菜单事件：不冒泡到画布右键菜单（右键在控制点上=删点，见 mousePressEvent）。"""
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_index is None:
            super().mouseMoveEvent(event)
            return
        x, y = self._to_normalized(event.position())
        index = self._drag_index
        last = len(self._points) - 1
        if index == 0:
            x = 0.0
        elif index == last:
            x = 1.0
        else:
            lower = self._points[index - 1][0]
            upper = self._points[index + 1][0]
            margin = 1e-4
            x = min(upper - margin, max(lower + margin, x))
        self._points[index] = [x, y]
        self.update()
        self.changed.emit()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_index is not None:
            self._drag_index = None
            self.gesture_end.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
