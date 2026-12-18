"""预览控件：逐帧播放器（GIF 走 Wand、APNG 走 Pillow）+ 棋盘格透明背景预览标签。

两个播放器的契约相同（`start/pause/resume/stop` + `on_frame(raw, w, h)`），
面板侧共用同一条显示通路；差别只在解码来源与时间信息来源（ADR-0144）。

出帧上限（ADR-0146）：两个播放器都支持 `set_fps_limit(fps)`，「丢帧保时长」——
固定墙钟周期出拍，按原生帧延迟累积跳过应落下帧，序列总时长不变。解码是随机
访问的（Wand coalesce 序列 / Pillow 全帧列表），被跳过的帧不会解码，因此限帧
能真实降低开销；走 `QMovie` 的素材不能丢帧（见 parameter_panel 的首帧保底）。
"""

from __future__ import annotations

import time

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.color_tokens import DARK
from ..media.image_utils import _wand_rgba_bytes
from ..media.imagemagick import configure_imagemagick, require_wand
from ..ui.fps_meter import note_paint
from .preview_clock import render_clock


def planned_steps(
    durations: list[int] | tuple[int, ...],
    index: int,
    period_ms: float,
    accum_ms: float,
) -> tuple[int, float]:
    """按墙钟累积推进：返回 ``(本拍应前进的帧数, 余量 ms)``（丢帧保时长）。

    ``durations`` 循环取用（与播放器回卷一致），单帧时长下限 10ms（与
    ``_delay_ms`` 同口径）。``accum_ms`` 为上一拍留下的余量，本拍先加上
    ``period_ms`` 再逐帧扣减——扣掉的时长都真实流逝过，因此整轮播放时长
    与原生一致，只是落下的帧被跳过。上限 = 序列长度（周期长于整轮时每拍
    最多前进一轮）。
    """
    count = len(durations)
    if count <= 0:
        return 0, 0.0
    accumulated = accum_ms + period_ms
    steps = 0
    while steps < count and accumulated >= max(10, durations[(index + steps) % count]):
        accumulated -= max(10, durations[(index + steps) % count])
        steps += 1
    return steps, accumulated


def next_delay_ms(due_ms: float, now_ms: float, delay_ms: float) -> tuple[float, int]:
    """固定时间轴上的下一次唤醒：返回 ``(新到期时刻, 本次等待毫秒)``。

    为什么不用「每拍 ``start(帧延迟)``」：那样等待时间从**回调结束时刻**重新起算，
    每拍丢掉一次回调开销；而 Windows 默认定时器粒度 15.625ms 会把「16ms 等待」
    落到下一个网格点上。两者叠加会让 16ms 素材实跑成 31.25ms（约 33 拍/秒）——
    CI 上 ``test_apng_player_without_limit_plays_native_rate`` 实测 33 vs 基准 61
    就是这个机制（本机被其它程序抬高了计时器分辨率才没暴露）。

    改为**累计到期时刻**：到期时刻只按帧延迟前进，迟到就立即补拍（等待 0），
    于是速率不再被粒度或回调开销砍半；落后超过一整帧（卡顿/断点）时重同步，
    避免长尾追帧空转。
    """
    nxt = due_ms + delay_ms
    if nxt <= now_ms - delay_ms:
        nxt = now_ms + delay_ms
    return nxt, max(0, int(round(nxt - now_ms)))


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
        self._playing = False
        self._on_frame = None
        # 出帧上限（ADR-0146/ADR-0147）：None = 不限（逐帧按原生延迟，Coarse 定时器）；
        # 有值时改由进程共享的**统一帧钟**驱动（`advance`），一拍最多换一帧，
        # 拍长 = 1000/fps，按原生帧延迟累积丢帧（时长不变）。
        self._fps_limit: int | None = None
        self._accum_ms = 0.0
        # 原生路径的**累计到期时刻**（ms，time.monotonic 基准；None = 重新起算）。
        # 见 next_delay_ms：每拍只按帧延迟前进，不把回调开销再叠加进去。
        self._due_ms: float | None = None

    def set_fps_limit(self, fps: int | None) -> None:
        """设置出帧上限（fps；None = 不限），播放中立即生效（切驱动源，不重建）。"""
        fps = int(fps) if fps else None
        if fps == self._fps_limit:
            return
        self._fps_limit = fps
        self._accum_ms = 0.0
        self._due_ms = None
        if not self._playing:
            return
        if fps:
            self._timer.stop()
            render_clock().register(self, fps)
        else:
            render_clock().unregister(self)
            self._schedule_native()

    def start(self, path: str, durations: list[int], loop: int, on_frame) -> bool:
        """打开 GIF 并 coalesce；成功后立即回调 ``on_frame(raw_rgba, w, h)`` 显示首帧并启动播放。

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
        self._accum_ms = 0.0
        self._due_ms = None
        self._on_frame = on_frame
        self._show(0)
        self._playing = True
        self._start_driving()
        return True

    def _start_driving(self) -> None:
        """按是否有上限选择驱动源：统一帧钟（限帧）或自身定时器（原生）。"""
        if self._fps_limit:
            self._timer.stop()
            render_clock().register(self, self._fps_limit)
            return
        self._schedule_native()

    def _show(self, index: int) -> None:
        try:
            raw, width, height = _wand_rgba_bytes(self._wand.sequence[index])
            if self._on_frame is not None:
                self._on_frame(raw, width, height)
        except Exception:
            # 解码失败：停止出帧（不动 wand——start() 里首次显示失败也要能正常返回）
            self._playing = False
            render_clock().unregister(self)
            self._timer.stop()
            self._due_ms = None

    def _delay_ms(self) -> int:
        if not self._durations:
            return 100
        return max(10, self._durations[min(self._index, len(self._durations) - 1)])

    def _schedule_native(self) -> None:
        # 原生延迟出帧必须 Precise（ADR-0148）；等待按**累计到期时刻**算，迟到立即
        # 补拍——见 next_delay_ms。每拍 start(帧延迟) 会把回调开销与 15.625ms 系统
        # 网格叠加成两倍帧长（CI 实测 16ms 素材只有 33 拍/秒）。
        self._timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        delay = float(self._delay_ms())
        now = time.monotonic() * 1000.0
        if self._due_ms is None:
            self._due_ms = now + delay
            wait = int(round(delay))
        else:
            self._due_ms, wait = next_delay_ms(self._due_ms, now, delay)
        self._timer.start(max(0, wait))

    def _next(self) -> None:
        """原生路径：按帧延迟逐帧推进（不定时重排程）。"""
        self._index += 1
        if self._index >= self._count:
            self._repeats += 1
            if self._loop and self._repeats >= self._loop:
                self._timer.stop()
                self._playing = False
                return
            self._index = 0
        self._show(self._index)
        self._schedule_native()

    def advance(self, period_ms: float) -> None:
        """统一帧钟驱动（ADR-0147）：按拍长累积原生时间，跳过应丢的帧后换一帧。"""
        if not self._playing or not self._durations:
            return
        steps, self._accum_ms = planned_steps(
            self._durations, self._index, period_ms, self._accum_ms
        )
        if not steps:
            return  # 本拍不出帧（只消耗墙钟，不解码不重绘）
        ended = False
        for _ in range(steps):
            self._index += 1
            if self._index >= self._count:
                self._repeats += 1
                if self._loop and self._repeats >= self._loop:
                    ended = True
                    break
                self._index = 0
        self._show(self._index)
        if ended:
            self._playing = False
            render_clock().unregister(self)

    def pause(self) -> None:
        """暂停播放：停止帧定时器并退出统一帧钟（当前帧保持显示）。

        窗口最小化/非前台时由面板调用，消除空闲时的换帧解码与重绘开销。
        """
        self._playing = False
        render_clock().unregister(self)
        self._timer.stop()
        self._due_ms = None

    def resume(self) -> None:
        """恢复播放：重新按上限/原生延迟驱动。"""
        if self._wand is not None:
            self._accum_ms = 0.0
            self._due_ms = None
            self._playing = True
            self._start_driving()

    def stop(self) -> None:
        self._playing = False
        render_clock().unregister(self)
        self._timer.stop()
        self._due_ms = None
        if self._wand is not None:
            try:
                self._wand.close()
            except Exception:
                pass
            self._wand = None




class ApngPreviewPlayer(QtCore.QObject):
    """Pillow 解码的 APNG 逐帧播放器（Qt 读 PNG 只解首帧，不认 acTL 动画块）。

    与 ``GifPreviewPlayer`` 同契约（``start`` / ``pause`` / ``resume`` / ``stop``，每帧
    回调 ``on_frame(raw_rgba, w, h)``），面板侧复用同一条 ``_on_gif_frame`` 显示通路
    （透明区域与序列预览一致）。差别在解码与时间信息：APNG 没有 GIF 那样可扫的块结构，
    Qt 的 QMovie 实测 ``imageCount=1`` / ``supportsAnimation=False``（ADR-0144），因此
    用 Pillow 逐帧 ``seek``——帧数、每帧 duration、循环次数全部由 Pillow 给出，不需要
    自写 APNG 块解析。

    开播时一次性解码全部帧并**立即关闭文件**（Windows 下不长期占缓存文件锁，重跑/清缓存
    可以替换它），内存与帧数上限沿用 GIF 预览同口径；超限或解码失败返回 ``False``，
    调用方回退静态首帧。
    """

    def __init__(self, parent=None, *, max_frames: int = 512, memory_budget: int = 64 * 1024 * 1024):
        super().__init__(parent)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._next)
        self._max_frames = int(max_frames)
        self._memory_budget = int(memory_budget)
        self._frames: list[bytes] = []
        self._width = 0
        self._height = 0
        self._durations: list[int] = []
        self._loop = 1          # 0 = 无限，正数 = 循环次数
        self._index = 0
        self._repeats = 0
        self._playing = False
        self._on_frame = None
        # 出帧上限（ADR-0146/ADR-0147）：与 GifPreviewPlayer 同款——限帧时由统一
        # 帧钟驱动、丢帧保时长；未设上限时自身定时器按原生延迟出帧。
        self._fps_limit: int | None = None
        self._accum_ms = 0.0
        # 原生路径的**累计到期时刻**（ms，time.monotonic 基准；None = 重新起算）。
        # 见 next_delay_ms：每拍只按帧延迟前进，不把回调开销再叠加进去。
        self._due_ms: float | None = None

    def set_fps_limit(self, fps: int | None) -> None:
        """设置出帧上限（fps；None = 不限），播放中立即生效（切驱动源，不重建）。"""
        fps = int(fps) if fps else None
        if fps == self._fps_limit:
            return
        self._fps_limit = fps
        self._accum_ms = 0.0
        self._due_ms = None
        if not self._playing:
            return
        if fps:
            self._timer.stop()
            render_clock().register(self, fps)
        else:
            render_clock().unregister(self)
            self._schedule_native()

    def start(self, path: str, on_frame) -> bool:
        """解码 APNG 全部帧；成功后立即回调 ``on_frame(raw_rgba, w, h)`` 显示首帧并启动播放。"""
        try:
            from PIL import Image

            with Image.open(path) as image:
                count = int(getattr(image, "n_frames", 1))
                if count <= 1 or count > self._max_frames:
                    return False
                image.seek(0)
                width, height = image.size
                if count * width * height * 4 > self._memory_budget:
                    return False
                frames: list[bytes] = []
                durations: list[int] = []
                for index in range(count):
                    image.seek(index)
                    frames.append(image.convert("RGBA").tobytes())
                    durations.append(int(image.info.get("duration") or 0))
                loop = image.info.get("loop", 0)
        except Exception:
            self.stop()
            return False
        self._frames = frames
        self._width = width
        self._height = height
        self._durations = durations
        # Pillow 语义：loop=0 无限、None 未声明（播放一次）、正数 = 循环次数。
        self._loop = 0 if loop == 0 else int(loop or 1)
        self._index = 0
        self._repeats = 0
        self._accum_ms = 0.0
        self._due_ms = None
        self._on_frame = on_frame
        self._show(0)
        self._playing = True
        self._start_driving()
        return True

    def _start_driving(self) -> None:
        """按是否有上限选择驱动源：统一帧钟（限帧）或自身定时器（原生）。"""
        if self._fps_limit:
            self._timer.stop()
            render_clock().register(self, self._fps_limit)
            return
        self._schedule_native()

    def _show(self, index: int) -> None:
        if not (0 <= index < len(self._frames)):
            self.stop()
            return
        if self._on_frame is not None:
            self._on_frame(self._frames[index], self._width, self._height)

    def _delay_ms(self) -> int:
        if not self._durations:
            return 100
        value = self._durations[min(self._index, len(self._durations) - 1)]
        return max(10, value) if value else 100

    def _schedule_native(self) -> None:
        # 原生延迟出帧必须 Precise（ADR-0148）；等待按**累计到期时刻**算，迟到立即
        # 补拍——见 next_delay_ms。每拍 start(帧延迟) 会把回调开销与 15.625ms 系统
        # 网格叠加成两倍帧长（CI 实测 16ms 素材只有 33 拍/秒）。
        self._timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        delay = float(self._delay_ms())
        now = time.monotonic() * 1000.0
        if self._due_ms is None:
            self._due_ms = now + delay
            wait = int(round(delay))
        else:
            self._due_ms, wait = next_delay_ms(self._due_ms, now, delay)
        self._timer.start(max(0, wait))

    def _next(self) -> None:
        """原生路径：按帧延迟逐帧推进。"""
        self._index += 1
        if self._index >= len(self._frames):
            self._repeats += 1
            if self._loop and self._repeats >= self._loop:
                self._timer.stop()
                self._playing = False
                return
            self._index = 0
        self._show(self._index)
        self._schedule_native()

    def advance(self, period_ms: float) -> None:
        """统一帧钟驱动（ADR-0147）：按拍长累积原生时间，跳过应丢的帧后换一帧。"""
        if not self._playing or not self._durations:
            return
        steps, self._accum_ms = planned_steps(
            self._durations, self._index, period_ms, self._accum_ms
        )
        if not steps:
            return
        ended = False
        for _ in range(steps):
            self._index += 1
            if self._index >= len(self._frames):
                self._repeats += 1
                if self._loop and self._repeats >= self._loop:
                    ended = True
                    break
                self._index = 0
        self._show(self._index)
        if ended:
            self._playing = False
            render_clock().unregister(self)

    def pause(self) -> None:
        """暂停播放：停止帧定时器并退出统一帧钟（当前帧保持显示）。"""
        self._playing = False
        render_clock().unregister(self)
        self._timer.stop()
        self._due_ms = None

    def resume(self) -> None:
        """恢复播放：重新按上限/原生延迟驱动。"""
        if self._frames:
            self._accum_ms = 0.0
            self._due_ms = None
            self._playing = True
            self._start_driving()

    def stop(self) -> None:
        self._playing = False
        render_clock().unregister(self)
        self._timer.stop()
        self._due_ms = None
        self._frames = []
        self._durations = []
        self._on_frame = None


class CheckerPreviewLabel(QtWidgets.QLabel):
    """预览框：自绘背景/棋盘格/边框/内容；1:1 内容按设备像素绘制（ADR-0086 终版）。

    高 DPI 问题的根源：QLabel 内建 ``setPixmap`` 把 pixmap 当「UI 元素」按
    **逻辑单位**绘制——256px 的图在 175% 屏幕被放大到 448 设备像素
    （1.75× 插值）→ 边缘模糊。

    最终策略（经用户反复权衡确定）：

    - **优先保证图片内容像素精准**：1:1 内容按设备像素 1:1 绘制（目标 =
      物理÷当前 DPR 的逻辑矩形，关平滑 → 每个源像素恰好对应一个设备像素，
      与 100% 屏渲染逐位相同）；**预览框跟随图片，只放不缩**（框 =
      max(物理÷当前 DPR, 空载框)：大素材图贴满框，小素材保持空载框并居中
      ——运行前后/存盘读盘节点尺寸一致，布局与背景框归属稳定，ADR-0166），
      不追求跨缩放屏幕的框尺寸一致。
    - **跨屏重建**：拖动窗口发现显示器放大倍率变化后（鼠标松开后），
      MainWindow 按**窗口句柄的实时 DPR** 调 ``refresh_dpr(dpr)`` 重建所有
      1:1 预览——嵌入代理的标签 ``devicePixelRatioF()`` 跨屏后实测不更新
      （重跑/refresh/update 均无效），必须用外部实时值显式传入。
    - **棋盘格/背景/边框维持旧行为**：棋盘格瓦片**不设** devicePixelRatio，
      ``drawTiledPixmap`` 按逻辑单位平铺（随 UI 缩放，用户实测任何缩放下
      都清晰，非本问题）；背景默认深色、边框 1 设备像素，均自绘（样式表
      背景在自绘 paintEvent 下不会参与绘制）。
    - **空载尺寸与原方案一致**：无内容时预览框固定 200×200（1:1 与适配
      模式同）。
    """

    CHECKER_CELL_PX = 8   # 单格边长（逻辑像素）；图样固定逻辑尺寸
    CHECKER_COLORS = DARK.checker  # 暗黑棋盘格
    # CHECKER_COLORS = ("#FFFFFF", "#C8C8C8")  # PS 默认白/浅灰
    DEFAULT_BG = DARK.bg
    DEFAULT_BORDER = DARK.border
    PLACEHOLDER_COLOR = DARK.muted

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
        # 显式 DPR 覆盖（跨屏重建用）：None = 取标签自身 devicePixelRatioF；
        # 窗口跨屏后该值可能不更新（实测），由 MainWindow 以窗口句柄实时
        # DPR 显式设置。粘性：设置后持续生效，直到下次 refresh_dpr 更新。
        self._dpr_override: float | None = None

    # ------------------------------------------------------------------
    # 模式/内容 API（面板统一只喂原始 QPixmap）
    # ------------------------------------------------------------------

    def set_1to1(self, enabled: bool) -> None:
        """1:1 模式：预览框 = 素材物理像素 ÷ 当前 DPR（跟随图片），不缩放不裁剪。"""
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
            self.update()
        # 空内容时固定为框尺寸（含 1:1 模式：新建即 200×200，与原方案一致；
        # 不能只在 box 变化时设置——1:1 面板的默认 _fit_box 已是 200×200，
        # 早退会漏掉 setFixedSize，布局按文本 sizeHint 收缩成很小的框）。
        if self._content is None and self.size() != box:
            self.setFixedSize(box)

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

    # ------------------------------------------------------------------
    # DPR 取值与跨屏重建
    # ------------------------------------------------------------------

    def _current_dpr(self) -> float:
        """当前生效 DPR：跨屏重建显式传入的窗口 DPR 优先，否则标签自身值。"""
        if self._dpr_override is not None:
            return self._dpr_override
        return self.devicePixelRatioF()

    def refresh_dpr(self, dpr: float) -> None:
        """窗口跨屏/系统缩放变化后重建：按显式 DPR 重算 1:1 框尺寸并重绘。

        MainWindow 检测到显示器放大倍率变化（鼠标松开后）对全部 1:1 面板
        调用。显式传窗口句柄的实时 DPR——嵌入代理的标签 devicePixelRatioF
        跨屏后实测不更新（重跑/refresh/update 均无效），必须用外部实时值。
        """
        self._dpr_override = float(dpr)
        self._update_size()
        self.update()

    def _update_size(self) -> None:
        """按当前模式/内容/DPR 重算固定尺寸；变化时发 geometry_changed。

        1:1 = 素材物理像素 ÷ 当前 DPR，**只放不缩**（下限 ``_fit_box``）：
        小素材不再让预览框（进而节点板）小于空载尺寸——运行前后/存盘读盘
        节点尺寸一致，布局与背景框归属稳定（ADR-0166）；大素材照旧撑框。
        仅尺寸变化才 setFixedSize + 发 geometry_changed（GIF 帧尺寸恒定，
        逐帧触发会把每帧变成一次节点重排，空转数分钟有几率 0xC0000005）。
        """
        if self._mode_1to1 and self._content is not None:
            dpr = self._current_dpr()
            new_size = QtCore.QSize(
                int(self._content.width() / dpr + 0.5),
                int(self._content.height() / dpr + 0.5),
            ).expandedTo(self._fit_box)
            if new_size != self.size():
                self.setFixedSize(new_size)
                self.geometry_changed.emit()
        elif not self._mode_1to1 and self._content is None:
            if self._fit_box != self.size():
                self.setFixedSize(self._fit_box)

    # ------------------------------------------------------------------
    # 棋盘格开关与瓦片（逻辑平铺，随 UI 缩放；不设 DPR——旧行为，用户实测无问题）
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
        """棋盘格瓦片（2×2 格，dpr=1.0 逻辑平铺，惰性生成一次）。"""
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

    # ------------------------------------------------------------------
    # 跨屏 DPR 变化（框 DPR 无关，只需重绘让内容按当前 DPR 重画）
    # ------------------------------------------------------------------

    def event(self, event) -> bool:
        if event.type() == QtCore.QEvent.Type.DevicePixelRatioChange:
            # 窗口跨屏/系统缩放变更：内容按新 DPR 重画（1:1 目标 = 物理÷当前
            # DPR）；框尺寸不变，无需重算几何。
            self.update()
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

    def _target_1to1(self) -> QtCore.QRectF:
        """1:1 内容的目标矩形（逻辑单位）：物理 ÷ 当前 DPR，框内居中。

        框 = 内容尺寸（大素材）或空载框下限（小素材只放不缩，ADR-0166）；
        居中偏移按设备像素取整，源像素仍恰好落在设备像素网格上。
        """
        content = self._content
        if content is None:
            return QtCore.QRectF()
        dpr = self._current_dpr()
        w = content.width() / dpr
        h = content.height() / dpr
        dx = max(0, int((self.width() * dpr - content.width()) / 2.0))
        dy = max(0, int((self.height() * dpr - content.height()) / 2.0))
        return QtCore.QRectF(dx / dpr, dy / dpr, w, h)

    def paintEvent(self, event) -> None:
        note_paint()  # 状态栏「绘制 fps」的唯一计数点（ADR-0146）
        dpr = self._current_dpr()
        painter = QtGui.QPainter(self)
        # 背景：棋盘格 / 纯色 / 默认深色
        if self._checker_enabled:
            painter.drawTiledPixmap(self.rect(), self._tile())
        else:
            painter.fillRect(self.rect(), QtGui.QColor(self._bg_color or self.DEFAULT_BG))
        # 内容
        if self._content is not None and not self._content.isNull():
            if self._mode_1to1:
                # 1:1：目标 = 物理 ÷ 当前 DPR 的逻辑矩形，框内居中（框 = 内容
                # 尺寸或只放不缩下限，见 _target_1to1）；关闭平滑 → 每个源
                # 像素恰好对应一个设备像素（与 100% 屏渲染逐位相同）。
                painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, False)
                painter.drawPixmap(
                    self._target_1to1(),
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
        # 边框：1 设备像素（1.0/dpr 逻辑），直接 drawRect（不内缩；用户实测
        # 边框与本现象无关，仅维持旧版视觉）。
        pen = QtGui.QPen(QtGui.QColor(self.DEFAULT_BORDER))
        pen.setWidthF(1.0 / dpr)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.drawRect(QtCore.QRectF(0.0, 0.0, self.width(), self.height()))
        painter.end()
