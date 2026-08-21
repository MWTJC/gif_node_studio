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
    """预览框：自绘背景/棋盘格/边框/内容，高 DPI 下按设备像素 1:1 显示。

    QLabel 内建 ``setPixmap`` 按**逻辑单位**绘制（dpr=1.0 的图在 175% 屏幕
    被放大 1.75× 插值 → 边缘模糊，且预览框尺寸在创建时按物理像素设定后
    跨屏不更新——窗口从 175% 屏幕拖到 100% 屏幕仍模糊）。本类把 DPR 逻辑
    全部收进 paintEvent：

    - **1:1 模式**（``set_1to1(True)``）：目标矩形 = 物理像素 ÷ 当前标签 DPR
      的**逻辑**矩形（``QRectF(0, 0, w/dpr, h/dpr)``），关闭 SmoothPixmapTransform
      → 恰好每个源像素对应一个设备像素，与 100% 屏幕渲染**逐位相同**
      （实测 256×256 测试图在 QT_SCALE_FACTOR=1.75 与 1.0 的 grab 差异为 0 像素）；
      预览框逻辑尺寸 = 物理 ÷ 当前标签 DPR（round），仅尺寸变化才
      setFixedSize + 发 ``geometry_changed``（GIF 帧尺寸恒定，逐帧触发会把
      每帧变成一次节点重排）。
    - **适配模式**（``set_1to1(False)`` + ``set_fit_box``）：目标 = 固定框内
      保持纵横比的 contain 逻辑矩形（默认不放大），平滑 → 单轮设备分辨率缩放。
    - **背景/棋盘格/边框自绘**：样式表不再设 background/border。棋盘格瓦片
      ``setDevicePixelRatio(标签 DPR)`` 并按 DPR 缓存（跨屏变化重建）→
      ``drawTiledPixmap`` 平铺即设备像素 1:1（8px 格子任何缩放屏幕一致，
      实测：不设 DPR 时 175% 屏格子变 14 设备像素）；边框 pen 宽
      ``1.0/dpr`` 逻辑 = 1 设备像素。
    - **跨屏拖动**：``on_screen_changed()``（MainWindow.changeEvent 收到
      ScreenChangeInternal 后调用，或本类收到 DevicePixelRatioChange 事件）→
      重建棋盘格瓦片 + 按新 DPR 重算固定尺寸 + 重绘。
    """

    CHECKER_CELL_PX = 8   # 单格边长（设备像素）；图样固定像素尺寸
    CHECKER_COLORS = ("#232323", "#181818")  # 暗黑棋盘格
    # CHECKER_COLORS = ("#FFFFFF", "#C8C8C8")  # PS 默认白/浅灰
    DEFAULT_BG = "#14161a"
    DEFAULT_BORDER = "#444"
    PLACEHOLDER_COLOR = "#8a9099"

    # 预览框内容/尺寸变化时发出（节点侧据此重排嵌入式面板）。
    geometry_changed = QtCore.Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._content: QtGui.QPixmap | None = None
        self._mode_1to1 = True
        self._fit_box = QtCore.QSize(200, 200)
        self._fit_upscale = False
        self._bg_color: str | None = None     # None = 默认深色背景
        self._checker_enabled = False
        self._checker_tile: QtGui.QPixmap | None = None
        self._checker_tile_dpr = 0.0

    # ------------------------------------------------------------------
    # 模式/内容 API（面板统一只喂原始 QPixmap）
    # ------------------------------------------------------------------

    def set_1to1(self, enabled: bool) -> None:
        """1:1 模式：预览框 = 素材原始像素尺寸（÷ 标签 DPR），不缩放不裁剪。"""
        enabled = bool(enabled)
        if enabled != self._mode_1to1:
            self._mode_1to1 = enabled
            self._update_size()
            self.update()

    def set_fit_box(self, w: int, h: int) -> None:
        """适配模式的目标框（逻辑单位）；无内容时预览框固定为该尺寸。"""
        box = QtCore.QSize(int(w), int(h))
        if box != self._fit_box:
            self._fit_box = box
            if self._content is None:
                self.setFixedSize(box)
            self.update()

    def set_fit_upscale(self, enabled: bool) -> None:
        """适配模式下是否允许把小于框的内容放大填满（默认 False=只缩不放）。"""
        enabled = bool(enabled)
        if enabled != self._fit_upscale:
            self._fit_upscale = enabled
            self.update()

    def set_content(self, pixmap: QtGui.QPixmap) -> None:
        """喂入原始 QPixmap（物理像素，dpr=1.0）；尺寸/DPR/绘制全在标签内处理。"""
        self._content = pixmap
        self._update_size()
        self.update()

    def clear_content(self) -> None:
        """清空内容；1:1 模式恢复默认框尺寸（与 release_preview 行为一致）。"""
        had = self._content is not None
        self._content = None
        if self._mode_1to1 and had:
            # 静默复位（不触发 geometry_changed：释放预览时节点多半正在被删除）
            self.setFixedSize(self._fit_box)
        self.update()

    def _update_size(self) -> None:
        """按当前模式/内容/标签 DPR 重算固定尺寸；变化时发 geometry_changed。"""
        if self._mode_1to1 and self._content is not None:
            dpr = self.devicePixelRatioF()
            new_size = QtCore.QSize(
                int(self._content.width() / dpr + 0.5),
                int(self._content.height() / dpr + 0.5),
            )
            if new_size != self.size():
                self.setFixedSize(new_size)
                self.geometry_changed.emit()
        elif not self._mode_1to1 and self._content is None:
            if self._fit_box != self.size():
                self.setFixedSize(self._fit_box)

    # ------------------------------------------------------------------
    # 棋盘格开关与瓦片（瓦片按标签 DPR 缓存，跨屏重建）
    # ------------------------------------------------------------------

    def set_checker_enabled(self, enabled: bool) -> None:
        """开启/关闭棋盘格底纹（只触发重绘，不触碰样式表/内容）。"""
        enabled = bool(enabled)
        if enabled != self._checker_enabled:
            self._checker_enabled = enabled
            self.update()

    def checker_enabled(self) -> bool:
        return self._checker_enabled

    def set_bg_color(self, color: str | None) -> None:
        """纯色背景（CSS 色值）；None = 默认深色。棋盘格开启时优先。"""
        if color != self._bg_color:
            self._bg_color = color
            self.update()

    def _tile(self) -> QtGui.QPixmap:
        """棋盘格瓦片（2×2 格）；按标签 DPR 生成并缓存（跨屏 DPR 变化重建）。"""
        dpr = self.devicePixelRatioF()
        if self._checker_tile is None or self._checker_tile_dpr != dpr:
            cell = self.CHECKER_CELL_PX
            tile = QtGui.QPixmap(cell * 2, cell * 2)
            tile.fill(QtGui.QColor(self.CHECKER_COLORS[0]))
            painter = QtGui.QPainter(tile)
            painter.fillRect(0, 0, cell, cell, QtGui.QColor(self.CHECKER_COLORS[1]))
            painter.fillRect(cell, cell, cell, cell, QtGui.QColor(self.CHECKER_COLORS[1]))
            painter.end()
            # 平铺尺寸按设备像素 1:1：瓦片标 DPR 后 drawTiledPixmap 以
            # 物理/dpr 逻辑单位平铺 → 任何缩放屏幕格子都是固定设备像素。
            tile.setDevicePixelRatio(dpr)
            self._checker_tile = tile
            self._checker_tile_dpr = dpr
        return self._checker_tile

    # ------------------------------------------------------------------
    # 跨屏 DPR 变化
    # ------------------------------------------------------------------

    def on_screen_changed(self) -> None:
        """窗口跨屏拖动（Windows 缩放比例变化）：按新 DPR 重算尺寸/瓦片并重绘。"""
        self._checker_tile = None
        self._checker_tile_dpr = 0.0
        self._update_size()
        self.update()

    def event(self, event) -> bool:
        # 标签自身的 DPR 变化（窗口移动/系统缩放变更）→ 与 on_screen_changed
        # 相同的重算路径；与 MainWindow.changeEvent(ScreenChangeInternal) 双保险。
        if event.type() == QtCore.QEvent.Type.DevicePixelRatioChange:
            self.on_screen_changed()
        return super().event(event)

    # ------------------------------------------------------------------
    # 自绘
    # ------------------------------------------------------------------

    def _fit_target(self) -> QtCore.QRectF:
        """适配模式的目标矩形：固定框内保持纵横比 contain（逻辑单位）。"""
        box = self._fit_box
        if self._content is None:
            return QtCore.QRectF(0.0, 0.0, box.width(), box.height())
        cw, ch = self._content.width(), self._content.height()
        if cw <= 0 or ch <= 0 or box.isEmpty():
            return QtCore.QRectF(0.0, 0.0, box.width(), box.height())
        scale = min(box.width() / cw, box.height() / ch)
        if not self._fit_upscale:
            scale = min(scale, 1.0)
        w, h = cw * scale, ch * scale
        x, y = (box.width() - w) / 2.0, (box.height() - h) / 2.0
        return QtCore.QRectF(x, y, w, h)

    def paintEvent(self, event) -> None:
        dpr = self.devicePixelRatioF()
        painter = QtGui.QPainter(self)
        # 背景：棋盘格 / 纯色 / 默认深色
        if self._checker_enabled:
            painter.drawTiledPixmap(self.rect(), self._tile())
        else:
            painter.fillRect(self.rect(), QtGui.QColor(self._bg_color or self.DEFAULT_BG))
        # 内容
        if self._content is not None and not self._content.isNull():
            if self._mode_1to1:
                # 1:1：目标 = 物理 ÷ 当前标签 DPR 的逻辑矩形，关闭平滑 →
                # 每个源像素恰好对应一个设备像素（与 100% 屏渲染逐位相同）。
                w = self._content.width() / dpr
                h = self._content.height() / dpr
                painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, False)
                painter.drawPixmap(
                    QtCore.QRectF(0.0, 0.0, w, h),
                    self._content,
                    QtCore.QRectF(self._content.rect()),
                )
            else:
                painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.drawPixmap(
                    self._fit_target(),
                    self._content,
                    QtCore.QRectF(self._content.rect()),
                )
        else:
            # 占位文本（无内容时；QLabel 自带文本绘制不再走 super，避免
            # 旧 pixmap/movie 残留路径与 QSS 背景参与绘制）。
            painter.setPen(QtGui.QColor(self.PLACEHOLDER_COLOR))
            painter.drawText(self.rect(), int(QtCore.Qt.AlignmentFlag.AlignCenter), self.text())
        # 边框：1 设备像素（1.0/dpr 逻辑），直接 drawRect（不内缩，覆盖内容
        # 最外 ~0.5 设备像素，视觉可接受；分数 DPR 下任何内缩都无法像素对齐）。
        pen = QtGui.QPen(QtGui.QColor(self.DEFAULT_BORDER))
        pen.setWidthF(1.0 / dpr)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.drawRect(QtCore.QRectF(0.0, 0.0, self.width(), self.height()))
        painter.end()
