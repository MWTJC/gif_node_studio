"""预览控件：Wand 解码的 GIF 逐帧播放器 + 棋盘格透明背景预览标签。"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ..media.image_utils import _wand_rgba_bytes
from ..media.imagemagick import configure_imagemagick, require_wand

class GifPreviewPlayer(QtCore.QObject):
    """Wand 解码的 GIF 逐帧播放器（透明区域与序列预览一致）。

    Qt 的 QMovie 会忽略 GIF 的透明色索引——把透明像素按调色板对应颜色
    **不透明**渲染（实测 transparent.gif：第 2 帧透明区域显示黑色、第 3–4 帧
    显示白色——各帧局部颜色表把索引 0 定义成不同颜色），因此带透明的 GIF
    预览改走本播放器：Wand coalesce 后逐帧直取 RGBA 字节（与格式化解包
    ``_format_animated_image`` 同源），QTimer 按帧延迟驱动换帧。

    仅用于小尺寸 GIF（估算 RGBA 内存 ≤ ``GIF_PREVIEW_MEMORY_BUDGET`` 且帧数
    有限）；大 GIF 仍走 QMovie 流式播放，避免预览卡顿与内存暴涨。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._next)
        self._wand = None
        self._durations: list[int] = []
        self._loop = 1          # 0 = 无限，正数 = 循环次数（调用方已归一化）
        self._count = 0
        self._index = 0
        self._repeats = 0
        self._on_frame = None

    def start(self, path: str, durations: list[int], loop: int, on_frame) -> bool:
        """打开 GIF 并 coalesce；成功后立即回调 ``on_frame(raw_rgba, w, h)`` 显示首帧并启动定时器。

        Wand/ImageMagick 不可用或解码失败时返回 ``False``（调用方回退 QMovie）。
        """
        try:
            require_wand(configure_imagemagick(), "GIF 预览")
            from wand.image import Image as WandImage

            self._wand = WandImage(filename=path)
            self._wand.coalesce()
        except Exception:
            self.stop()
            return False
        self._count = len(self._wand.sequence)
        self._durations = list(durations or [])
        self._loop = loop
        self._index = 0
        self._repeats = 0
        self._on_frame = on_frame
        self._show(0)
        self._schedule()
        return True

    def _show(self, index: int) -> None:
        try:
            raw, width, height = _wand_rgba_bytes(self._wand.sequence[index])
            if self._on_frame is not None:
                self._on_frame(raw, width, height)
        except Exception:
            self._timer.stop()  # 解码失败不再尝试换帧

    def _delay_ms(self) -> int:
        if not self._durations:
            return 100
        return max(10, self._durations[min(self._index, len(self._durations) - 1)])

    def _schedule(self) -> None:
        self._timer.start(self._delay_ms())

    def _next(self) -> None:
        self._index += 1
        if self._index >= self._count:
            self._repeats += 1
            if self._loop and self._repeats >= self._loop:
                self._timer.stop()
                return
            self._index = 0
        self._show(self._index)
        self._schedule()

    def pause(self) -> None:
        """暂停播放：停止帧定时器（当前帧保持显示）。

        窗口最小化/非前台时由面板调用，消除空闲时的换帧解码与重绘开销。
        """
        self._timer.stop()

    def resume(self) -> None:
        """恢复播放：按当前帧延迟重新启动帧定时器。"""
        if self._wand is not None:
            self._schedule()

    def stop(self) -> None:
        self._timer.stop()
        if self._wand is not None:
            try:
                self._wand.close()
            except Exception:
                pass
            self._wand = None




class CheckerPreviewLabel(QtWidgets.QLabel):
    """预览框：可绘制 PS 式棋盘格底纹（透明区域透出棋盘格）。

    棋盘格以**固定像素格子**平铺（``drawTiledPixmap``），图样尺寸只由
    ``CHECKER_CELL_PX`` 决定，**不受预览框尺寸/长宽比影响**（200×200 与
    1:1 大画布下格子大小一致）。开启时 paintEvent 先铺棋盘，再交回
    QLabel 绘制内容（图片/动画），透明像素直接透出棋盘格。
    """

    CHECKER_CELL_PX = 8   # 单格边长（像素）；图样固定像素尺寸
    CHECKER_COLORS = ("#232323", "#181818")  # 暗黑棋盘格
    # CHECKER_COLORS = ("#FFFFFF", "#C8C8C8")  # PS 默认白/浅灰

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._checker_enabled = True
        self._checker_tile: QtGui.QPixmap | None = None

    # ------------------------------------------------------------------
    # 棋盘格开关与瓦片
    # ------------------------------------------------------------------

    def set_checker_enabled(self, enabled: bool) -> None:
        """开启/关闭棋盘格底纹（只触发重绘，不触碰样式表/内容）。"""
        enabled = bool(enabled)
        if enabled != self._checker_enabled:
            self._checker_enabled = enabled
            self.update()

    def checker_enabled(self) -> bool:
        return self._checker_enabled

    def _tile(self) -> QtGui.QPixmap:
        """棋盘格瓦片（2×2 格，惰性生成一次）。"""
        if self._checker_tile is None:
            cell = self.CHECKER_CELL_PX
            tile = QtGui.QPixmap(cell * 2, cell * 2)
            tile.fill(QtGui.QColor(self.CHECKER_COLORS[0]))
            painter = QtGui.QPainter(tile)
            painter.fillRect(0, 0, cell, cell, QtGui.QColor(self.CHECKER_COLORS[1]))
            painter.fillRect(cell, cell, cell, cell, QtGui.QColor(self.CHECKER_COLORS[1]))
            painter.end()
            self._checker_tile = tile
        return self._checker_tile

    def paintEvent(self, event) -> None:
        if self._checker_enabled:
            painter = QtGui.QPainter(self)
            painter.drawTiledPixmap(self.rect(), self._tile())
            painter.end()
        super().paintEvent(event)
