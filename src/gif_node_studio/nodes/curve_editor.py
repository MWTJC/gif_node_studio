"""曲线编辑画布（接管型参数控件，ADR-0181 / ADR-0182 / ADR-0183）。

值模型：归一化控制点列表 ``[[x, y], ...]``（0..1，x 严格递增；端点可自由移动，ADR-0185）。
交互：点击/双击空白加点并拖动；拖控制点调整；右键控制点（非端点）删除。
背景：``data_source="first_frame"`` 喂入上游首帧（``set_image``）——按当前曲线实时套 LUT
渲染成「处理后效果图」作底图（控件内 numpy 查表，独立于节点执行系统，拖动即刷新）。
右上角「重置」：回到默认（恒等）曲线。
控件契约：``values()`` / ``set_values(dict)`` / ``changed`` / ``gesture_begin`` / ``gesture_end``
/ ``set_image(path)``。
"""

from __future__ import annotations

import numpy as np
from PIL import Image as PILImage
from PySide6 import QtCore, QtGui, QtWidgets

from ..core.color_tokens import DARK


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
    BG_COLOR = (43, 47, 54)
    BG_COLOR_HEX = "#2b2f36"

    def __init__(self, param, parent=None):
        super().__init__(parent)
        self._param = param
        default = param.default or ((0.0, 0.0), (1.0, 1.0))
        self._points: list[list[float]] = [[float(x), float(y)] for x, y in default]
        self._drag_index: int | None = None
        self._frame_rgba: np.ndarray | None = None  # SIZE×SIZE×4（底图，含 Alpha）
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor)
        self._reset_button = QtWidgets.QToolButton(self)
        self._reset_button.setText("重置")
        self._reset_button.setToolTip("恢复为恒等曲线（默认直线）")
        self._reset_button.setAutoRaise(True)
        self._reset_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._reset_button.clicked.connect(self.reset)
        self._reset_button.adjustSize()
        # 左上角放置（右上角是节点状态角标/端口区，放右上角会遮挡不可点，ADR-0184）
        self._reset_button.move(4, 4)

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

    def set_image(self, path) -> None:
        """喂入上游首帧（``data_source="first_frame"``，ADR-0183）：缩放缓存为 RGBA 底图。

        保留 Alpha（ADR-0184）：抠像类上游（超级键等）把背景变透明、透明像素的 RGB
        仍是原色——必须按 Alpha 合成到棋盘格上，否则预览看起来像「处理前」。
        """
        if not path:
            self._frame_rgba = None
            self.update()
            return
        try:
            with PILImage.open(path) as image:
                rgba = image.convert("RGBA")
                rgba.thumbnail((self.SIZE, self.SIZE))
                canvas_img = PILImage.new("RGBA", (self.SIZE, self.SIZE), (0, 0, 0, 0))
                canvas_img.paste(rgba, ((self.SIZE - rgba.width) // 2, (self.SIZE - rgba.height) // 2))
                self._frame_rgba = np.asarray(canvas_img, dtype=np.uint8).copy()
        except Exception:
            self._frame_rgba = None
        self.update()

    @classmethod
    def _checker_rgb(cls) -> np.ndarray:
        """棋盘格透明底（配色同预览控件 DARK.checker：亮格 / 暗格），按 8px 方格。"""
        bright = np.array([int(DARK.checker[0][i:i + 2], 16) for i in (1, 3, 5)], dtype=np.uint8)
        dark = np.array([int(DARK.checker[1][i:i + 2], 16) for i in (1, 3, 5)], dtype=np.uint8)
        yy, xx = np.mgrid[0:cls.SIZE, 0:cls.SIZE]
        mask = ((xx // 8 + yy // 8) % 2 == 0)
        checker = np.empty((cls.SIZE, cls.SIZE, 3), dtype=np.uint8)
        checker[mask] = bright
        checker[~mask] = dark
        return checker

    def reset(self) -> None:
        """回到默认（恒等）曲线（右上角「重置」按钮）。"""
        default = self._param.default or ((0.0, 0.0), (1.0, 1.0))
        self._points = [[float(x), float(y)] for x, y in default]
        self._drag_index = None
        self.update()
        self.changed.emit()

    # --- 曲线 LUT（与后端同一函数） ---

    def _lut(self):
        from ..media.backend_sequence import curves_lut

        try:
            return curves_lut(self._points)
        except ValueError:
            return None

    def processed_array(self) -> np.ndarray | None:
        """首帧底图套用当前曲线、并按 Alpha 合成到棋盘格后的展示用 RGB（ADR-0184）。

        无底图 / 曲线非法时返回 None；Alpha=0 的区域显示棋盘格而不是底图里的隐藏 RGB
        （否则超级键抠掉的区域看起来像没抠）。
        """
        if self._frame_rgba is None:
            return None
        lut = self._lut()
        if lut is None:
            return None
        rgb = lut[self._frame_rgba[..., :3]]
        alpha = self._frame_rgba[..., 3:4].astype(np.float64) / 255.0
        checker = self._checker_rgb().astype(np.float64)
        out = checker * (1.0 - alpha) + rgb.astype(np.float64) * alpha
        return np.clip(np.round(out), 0, 255).astype(np.uint8)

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
        painter.fillRect(self.rect(), QtGui.QColor(self.BG_COLOR_HEX))

        # 首帧处理后效果图作底图（实时套当前 LUT，独立于节点执行系统）
        processed = self.processed_array()
        if processed is not None:
            data = np.ascontiguousarray(processed).tobytes()
            qimage = QtGui.QImage(
                data, self.SIZE, self.SIZE, self.SIZE * 3, QtGui.QImage.Format.Format_RGB888
            ).copy()
            painter.setOpacity(0.9)
            painter.drawImage(0, 0, qimage)
            painter.setOpacity(1.0)

        span = self.SIZE - 2 * self.PAD
        grid_color = QtGui.QColor("#ffffff")
        grid_color.setAlpha(70)
        painter.setPen(QtGui.QPen(grid_color))
        for step in range(5):
            offset = self.PAD + span * step / 4.0
            painter.drawLine(QtCore.QPointF(offset, self.PAD), QtCore.QPointF(offset, self.SIZE - self.PAD))
            painter.drawLine(QtCore.QPointF(self.PAD, offset), QtCore.QPointF(self.SIZE - self.PAD, offset))
        # 恒等参考线（对角线）
        ref_color = QtGui.QColor("#ffffff")
        ref_color.setAlpha(110)
        ref_pen = QtGui.QPen(ref_color)
        ref_pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        painter.setPen(ref_pen)
        painter.drawLine(self._to_widget((0.0, 0.0)), self._to_widget((1.0, 1.0)))

        # 曲线（GIMP 式贝塞尔 LUT，与后端同一函数）
        lut = self._lut()
        if lut is None:
            lut = np.arange(256, dtype=np.uint8)
        polyline = QtGui.QPolygonF(
            [self._to_widget((index / 255.0, float(lut[index]) / 255.0)) for index in range(256)]
        )
        curve_pen = QtGui.QPen(QtGui.QColor("#8ab4f8"))
        curve_pen.setWidthF(2.0)
        painter.setPen(curve_pen)
        painter.drawPolyline(polyline)

        # 操作提示（底部小字）
        hint_pen = QtGui.QPen(QtGui.QColor("#e8eaed"))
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
            # 新增点立即重绘并通知参数变化（ADR-0182）
            self.update()
            self.changed.emit()
        self._drag_index = index
        self.gesture_begin.emit()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        """双击 = 加点（与单击同逻辑；双击的第二下是 DblClick 事件而非 Press）。"""
        self.mousePressEvent(event)

    def contextMenuEvent(self, event) -> None:
        """吞掉右键菜单事件：不冒泡到画布右键菜单（右键在控制点上=删点）。

        注意 QGraphicsProxyWidget 会把 contextMenuEvent 直接发给内嵌根控件（面板），
        由 ``ParameterPanel.contextMenuEvent`` 按位置转派到本控件（ADR-0183）。
        """
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_index is None:
            super().mouseMoveEvent(event)
            return
        x, y = self._to_normalized(event.position())
        index = self._drag_index
        last = len(self._points) - 1
        margin = 1e-4
        # 端点 x 可自由移动（与 Photoshop 对齐，ADR-0185）：只保持严格递增与 0..1 边界
        if index == 0:
            x = min(x, self._points[1][0] - margin) if last >= 1 else x
        elif index == last:
            x = max(x, self._points[last - 1][0] + margin)
        else:
            lower = self._points[index - 1][0]
            upper = self._points[index + 1][0]
            x = min(upper - margin, max(lower + margin, x))
        x = min(1.0, max(0.0, x))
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
