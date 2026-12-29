"""预览出帧上限（ADR-0146）：丢帧保时长 + 设置项 + 状态栏绘制计数。

覆盖：
- ``planned_steps``：按原生延迟累积推进——整轮时长不变、参数封顶、上限高于
  原生帧速时每拍只前进一帧；
- ``SettingsManager``：默认关闭 + 30 fps、10–240 钳制、重置、``preview_fps_cap()``；
- ``ApngPreviewPlayer.set_fps_limit``：限 30 时**出帧密度降到 30，但帧号推进
  速度保持原生**（时间尺度正确的丢帧）；
- 面板 QMovie 首帧保底：上限低于原生帧速 → 电影不 start（静态首帧）；上限高于
  原生帧速（含 5% 容差）→ 照常播放；
- ``FpsMeter``：画布刷新 / 预览框绘制 / 换帧三路计数，读取后清零；
- ``PreviewRenderClock``（ADR-0147）：单一帧钟同时驱动多个播放器，速率取
  各注册播放器限帧值的最小值，注销到空自动停表。

计时类断言一律与本机基准比较（同进程裸 ``QTimer`` 的拍数、帧钟 ``tick_count``），
不写绝对吞吐、也不写贴着量化速率的 fps 区间：Windows 默认定时器粒度 15.625ms 会把
16ms 量化成 31.25ms，绝对数字量到的是机器而不是播放器（ADR-0149）。
"""

from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image
from PySide6 import QtCore, QtGui, QtWidgets

from gif_node_studio.nodes.preview_widgets import (
    ApngPreviewPlayer,
    CheckerPreviewLabel,
    next_delay_ms,
    planned_steps,
)
from gif_node_studio.nodes.preview_clock import PreviewRenderClock, render_clock
from gif_node_studio.nodes.registry import node_class_by_kind
from gif_node_studio.ui.fps_meter import (
    FpsMeter,
    note_frame,
    note_paint,
    note_viewport_paint,
    take_counts,
)
from gif_node_studio.ui.settings_manager import (
    DEFAULT_PREVIEW_FPS,
    PREVIEW_FPS_MAX,
    PREVIEW_FPS_MIN,
    SettingsManager,
)


pytestmark = pytest.mark.decision("146")


def _spin(ms: int) -> None:
    """跑事件循环 ms 毫秒（播放器靠 QTimer 出帧）。"""
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _reference_ticks(interval_ms: int, window_ms: int) -> int:
    """本机在同一事件循环里按 ``interval_ms`` 可达的拍数——计时类断言的基准。"""
    ticks = []
    timer = QtCore.QTimer()
    timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
    timer.setInterval(interval_ms)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    _spin(window_ms)
    timer.stop()
    return len(ticks)


def _rgb_gif(path, count: int = 30, size=(48, 32), duration: int = 20):
    """生成**非透明** GIF（走 QMovie 路径）：每帧一块色块右移。"""
    frames = []
    for index in range(count):
        image = Image.new("RGB", size, (20, 20, 20))
        for x in range(index, index + 8):
            for y in range(8, 24):
                image.putpixel((x % size[0], y), (200, 40 + index * 5 % 200, 30))
        frames.append(image)
    # optimize=False：PIL 不做差量优化 → 不带透明索引（只有这类 GIF 走 QMovie 路径）
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration,
                   loop=0, optimize=False)
    return path


def _fast_apng(path, count: int = 30, size=(48, 32), duration: int = 16):
    frames = []
    for index in range(count):
        image = Image.new("RGBA", size, (0, 0, 0, 0))
        for x in range(index * 1, index * 1 + 6):
            for y in range(8, 24):
                image.putpixel((x % size[0], y), (200, 40, 30, 255))
        frames.append(image)
    frames[0].save(path, save_all=True, append_images=frames[1:], format="PNG",
                   duration=duration, loop=0)
    return path


def _make_panel(kind: str):
    node = node_class_by_kind(kind)()
    panel = node.create_panel()
    panel.resize(300, 460)
    panel.show()
    return node, panel


# ---------------------------------------------------------------------------
# planned_steps：丢帧保时长
# ---------------------------------------------------------------------------


def test_planned_steps_keeps_cycle_duration():
    """限 30fps 播 60 帧 @16ms（原生 960ms/轮）：拍数由墙钟决定，与原生时长一致。"""
    durations = [16] * 60
    accum, index, advanced, ticks = 0.0, 0, 0, 0
    while advanced < 60:
        steps, accum = planned_steps(durations, index, 1000.0 / 30.0, accum)
        index += steps
        advanced += steps
        ticks += 1
        assert ticks < 200, "一轮应在有限拍数内走完"
    # 960ms ÷ 33.3ms ≈ 29 拍；丢掉的帧不占拍数，总时长因此不变
    assert 24 <= ticks <= 34, f"一轮应约 29 拍（实际 {ticks}）"


def test_planned_steps_drops_frames_proportionally():
    """限 10fps 播 60ms/帧素材（原生 16.7fps）：每拍前进 1~2 帧并滚动余量。"""
    durations = [60] * 10
    accum, index, steps_list = 0.0, 0, []
    for _ in range(6):
        steps, accum = planned_steps(durations, index, 100.0, accum)
        index += steps
        steps_list.append(steps)
    assert steps_list == [1, 2, 2, 1, 2, 2], f"应交替 1/2 帧（实际 {steps_list}）"
    # 6 拍共 600ms 墙钟 → 应推进 10 帧（600/60），与原生时长一致
    assert index == 10


def test_planned_steps_no_drop_when_cap_above_native():
    """上限低于原生帧速时才有丢帧：周期 100ms > 帧长 60ms → 每拍只前进一帧。"""
    assert planned_steps([60] * 10, 0, 100.0, 0.0)[0] == 1
    assert planned_steps([16] * 10, 0, 100.0, 0.0)[0] == 6  # 100ms 内落下 6 帧


def test_planned_steps_capped_at_one_cycle():
    """周期远长于整轮：每拍最多前进一轮（不出现无界推进）。"""
    steps, accum = planned_steps([10] * 5, 0, 1000.0, 0.0)
    assert steps == 5
    assert accum >= 950.0, "扣掉整轮 50ms 后余量应保留"


def test_planned_steps_empty_durations():
    assert planned_steps([], 0, 100.0, 0.0) == (0, 0.0)


# ---------------------------------------------------------------------------
# 设置项
# ---------------------------------------------------------------------------


def _settings(tmp_path) -> SettingsManager:
    return SettingsManager(str(tmp_path / "settings.ini"))


def test_settings_preview_fps_defaults_off(tmp_path):
    settings = _settings(tmp_path)
    assert settings.preview_fps_enabled() is False
    assert settings.preview_fps_limit() == DEFAULT_PREVIEW_FPS == 30
    assert settings.preview_fps_cap() is None, "关闭时上限应为 None（调用方跳过限帧）"


def test_settings_preview_fps_roundtrip_and_clamp(tmp_path):
    settings = _settings(tmp_path)
    settings.set_preview_fps_enabled(True)
    settings.set_preview_fps_limit(60)
    assert settings.preview_fps_cap() == 60
    settings.set_preview_fps_limit(5)
    assert settings.preview_fps_limit() == PREVIEW_FPS_MIN == 10
    settings.set_preview_fps_limit(999)
    assert settings.preview_fps_limit() == PREVIEW_FPS_MAX == 240
    # 重新打开同一文件应保持（QSettings 持久化）
    reopened = _settings(tmp_path)
    assert reopened.preview_fps_enabled() is True
    assert reopened.preview_fps_limit() == PREVIEW_FPS_MAX


def test_settings_reset_restores_preview_fps(tmp_path):
    settings = _settings(tmp_path)
    settings.set_preview_fps_enabled(True)
    settings.set_preview_fps_limit(120)
    settings.reset()
    assert settings.preview_fps_enabled() is False
    assert settings.preview_fps_limit() == DEFAULT_PREVIEW_FPS
    assert settings.preview_fps_cap() is None


# ---------------------------------------------------------------------------
# 播放器：丢弃帧但保持时间尺度
# ---------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.decision("146", "147")
def test_apng_player_fps_limit_drops_frames_keeps_timeline(qt_app, tmp_path):
    """限 30fps：每拍最多换一帧（出帧数 = 帧钟拍数），帧号仍按原生 16ms 推进。"""
    path = _fast_apng(tmp_path / "fast.apng", count=60, duration=16)
    stamps = []
    player = ApngPreviewPlayer()
    player.set_fps_limit(30)
    clock = render_clock()
    ticks_before = clock.tick_count
    assert player.start(str(path), lambda raw, w, h: stamps.append(time.perf_counter())) is True
    _spin(1000)
    ticks = clock.tick_count - ticks_before
    player.stop()

    delivered = len(stamps) - 1  # 首帧由 start 立即回调
    assert ticks >= 10, f"限帧时帧钟应持续出拍（实际 {ticks}）"
    assert abs(delivered - ticks) <= 2, (
        f"限帧后每拍最多换一帧：出帧 {delivered} 应等于帧钟拍数 {ticks}"
    )
    # 时间尺度（丢帧保时长 vs clamp 的直接证据）：每拍 33.3ms 应前进 ≈2.08 帧
    # （60 帧 × 16ms = 960ms 一轮）。clamp 语义只会每拍前进 1 帧（advanced == ticks），
    # 与这里差一倍。不依赖实际拍数，因此与机器快慢无关。
    advanced = player._repeats * 60 + player._index
    expected = ticks * (1000.0 / 30.0) / 16.0
    assert abs(advanced - expected) <= 4, (
        f"每拍应按原生时间前进（推进 {advanced} 帧，拍数 {ticks} → 期望 ≈{expected:.1f}）"
    )


@pytest.mark.slow
@pytest.mark.decision("146", "148")
def test_apng_player_without_limit_plays_native_rate(qt_app, tmp_path):
    """未限帧：按素材帧延迟出帧，速率不低于本机裸定时器基准（不写绝对吞吐）。"""
    path = _fast_apng(tmp_path / "native.apng", count=60, duration=16)
    baseline = _reference_ticks(16, 1000)   # 同进程、同间隔的裸定时器拍数
    seen = []
    player = ApngPreviewPlayer()
    assert player.start(str(path), lambda raw, w, h: seen.append(1)) is True
    _spin(1000)
    player.stop()
    assert len(seen) >= 20, f"播放应持续出帧（实际 {len(seen)}）"
    assert len(seen) >= 0.9 * baseline, (
        f"未限帧时不应慢于裸定时器（播放 {len(seen)} vs 基准 {baseline} 拍/秒）"
    )


@pytest.mark.slow
@pytest.mark.decision("146", "147")
def test_apng_player_limit_switchable_while_playing(qt_app, tmp_path):
    """播放中改上限：立即按新排程出帧（无需重建播放器），每拍最多一帧。"""
    path = _fast_apng(tmp_path / "switch.apng", count=120, duration=16)
    seen = []
    player = ApngPreviewPlayer()
    clock = render_clock()
    assert player.start(str(path), lambda raw, w, h: seen.append(1)) is True
    _spin(300)
    before = len(seen)
    player.set_fps_limit(10)
    ticks_before = clock.tick_count
    _spin(700)
    ticks = clock.tick_count - ticks_before
    player.stop()
    after = len(seen) - before
    assert ticks >= 2, f"限 10fps 后帧钟应持续出拍（实际 {ticks}）"
    assert after <= ticks + 2, f"限 10fps 后每拍最多一帧（出帧 {after} vs 拍数 {ticks}）"


# ---------------------------------------------------------------------------
# 面板 QMovie 路径的首帧保底
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_panel_freezes_qmovie_when_cap_below_native(qt_app, tmp_path):
    """原生 50fps 的 GIF + 上限 10 → 只显示首帧（电影不 start、零换帧）。"""
    path = _rgb_gif(tmp_path / "fast.gif", count=30, duration=20)
    _, panel = _make_panel("gif_export")
    panel.set_preview_fps_limit(10)
    panel.show_preview(str(path))
    movie = getattr(panel, "_movie", None)
    assert movie is not None and movie.isValid()
    assert panel._movie_static_capped is True
    frames = []
    movie.frameChanged.connect(lambda number: frames.append(number))
    _spin(300)
    panel.release_preview()
    assert frames == [], "首帧保底不应继续换帧"
    assert panel._movie_static_capped is False, "释放预览应复位保底标记"


@pytest.mark.slow
def test_panel_plays_qmovie_when_cap_above_native(qt_app, tmp_path):
    """上限（60fps）高于原生（50fps）→ 命中不了上限，照常播放。"""
    path = _rgb_gif(tmp_path / "slow.gif", count=30, duration=20)
    _, panel = _make_panel("gif_export")
    panel.set_preview_fps_limit(60)
    panel.show_preview(str(path))
    movie = getattr(panel, "_movie", None)
    assert movie is not None and movie.isValid()
    assert panel._movie_static_capped is False
    frames = []
    movie.frameChanged.connect(lambda number: frames.append(number))
    _spin(300)
    panel.release_preview()
    assert len(frames) >= 5, f"应逐帧推进（实际 {len(frames)}）"


def test_panel_limit_change_rebuilds_preview(qt_app, tmp_path):
    """播放中改上限：按保存的预览路径重建，首帧保底随之切换。"""
    path = _rgb_gif(tmp_path / "rebuild.gif", count=30, duration=20)
    _, panel = _make_panel("gif_export")
    panel.set_preview_fps_limit(60)
    panel.show_preview(str(path))
    assert panel._movie_static_capped is False
    panel.set_preview_fps_limit(10)          # 上限低于原生 50fps → 重建为首帧
    assert panel._movie_static_capped is True
    assert panel._preview_path == str(path)
    panel.release_preview()


# ---------------------------------------------------------------------------
# 状态栏绘制计数
# ---------------------------------------------------------------------------


@pytest.mark.decision("147")
def test_fps_meter_counts_and_resets(qt_app):
    take_counts()
    note_viewport_paint()
    note_paint(3)
    note_frame(2)
    assert take_counts() == (1, 3, 2), "画布刷新 / 预览框绘制 / 换帧分别计数"
    assert take_counts() == (0, 0, 0), "读取后清零"

    meter = FpsMeter()
    seen = []
    meter.updated.connect(lambda viewport, paints, frames: seen.append((viewport, paints, frames)))
    note_viewport_paint()
    note_paint(9)
    meter._poll()
    assert seen == [(1, 9, 0)]


@pytest.mark.decision("147")
def test_viewport_paint_coalesces_per_event_loop_pass(qt_app):
    """同一轮事件循环内的多次重绘 = 一次界面刷新（真实场景一次换帧会触发两次局部重绘）。"""
    take_counts()
    note_viewport_paint()
    note_viewport_paint()
    note_viewport_paint()
    assert take_counts()[0] == 1, "同一批应合并为一次刷新"
    _spin(50)  # 下一轮事件循环 = 新批次
    note_viewport_paint()
    assert take_counts()[0] == 1


def test_preview_label_paint_is_counted(qt_app):
    """CheckerPreviewLabel 的每次自绘都进计数（状态栏口径的唯一来源）。"""
    take_counts()
    label = CheckerPreviewLabel("无预览")
    label.resize(64, 64)
    pixmap = QtGui.QPixmap(8, 8)
    pixmap.fill(QtGui.QColor(10, 20, 30))
    label.set_content(pixmap)
    label.grab()  # 触发一次同步自绘
    _viewport, paints, _frames = take_counts()
    assert paints >= 1, "预览框绘制应被计数"


# ---------------------------------------------------------------------------
# 统一帧钟（ADR-0147）：一拍推进全部在播预览
# ---------------------------------------------------------------------------


class _FakeTarget:
    def __init__(self):
        self.calls = 0
        self.periods = []

    def advance(self, period_ms):
        self.calls += 1
        self.periods.append(period_ms)


@pytest.mark.decision("147")
def test_render_clock_drives_all_targets_in_one_tick(qt_app):
    """一拍 === 一次 tick：多个目标在同一次 timeout 里被推进（视口因此只合成一次）。"""
    clock = PreviewRenderClock()
    first, second = _FakeTarget(), _FakeTarget()
    clock.register(first, 30)
    clock.register(second, 30)
    assert clock.rate() == 30
    clock._tick()
    assert first.calls == second.calls == 1, "同拍应推进全部目标"
    assert first.periods == second.periods == [clock.period_ms()]


@pytest.mark.decision("147")
def test_render_clock_rate_follows_minimum_limit(qt_app):
    clock = PreviewRenderClock()
    first, second = _FakeTarget(), _FakeTarget()
    clock.register(first, 60)
    clock.register(second, 24)
    assert clock.rate() == 24, "速率取注册者中最小限帧值"
    clock.unregister(second)
    assert clock.rate() == 60
    clock.unregister(first)
    assert clock.rate() is None, "无在播预览时停表"
    assert not clock._timer.isActive()


@pytest.mark.decision("147")
def test_render_clock_survives_dead_target(qt_app):
    """目标已销毁（节点删除）时注销自己，不影响其它在播预览。"""
    clock = PreviewRenderClock()
    alive = _FakeTarget()

    class Dead:
        def advance(self, period_ms):
            raise RuntimeError("Internal C++ object already deleted")

    clock.register(Dead(), 30)
    clock.register(alive, 30)
    clock._tick()
    assert alive.calls == 1
    assert len(clock._limits) == 1, "死目标应被摘除"


@pytest.mark.slow
@pytest.mark.decision("147")
def test_players_share_clock_when_capped(qt_app, tmp_path):
    """两个限帧播放器注册到同一帧钟：帧钟只在有在播限帧预览时运行。"""
    clock = render_clock()
    path = _fast_apng(tmp_path / "shared.apng", count=120, duration=16)
    first, second = ApngPreviewPlayer(), ApngPreviewPlayer()
    first.set_fps_limit(30)
    second.set_fps_limit(30)
    assert first.start(str(path), lambda *a: None) is True
    assert second.start(str(path), lambda *a: None) is True
    assert clock.rate() == 30
    assert len(clock._limits) == 2
    _spin(300)
    first.stop()
    second.stop()
    assert len(clock._limits) == 0, "停止播放应注销"
    assert clock.rate() is None


# ---------------------------------------------------------------------------
# 播放路径分流判据（Wand 自定义播放器 vs QMovie）
# ---------------------------------------------------------------------------


@pytest.mark.decision("144", "145")
def test_gif_routing_respects_frame_and_memory_budget(qt_app):
    """带透明索引的 GIF：帧数与 RGBA 估算内存都在预算内 → 走可丢帧的 Wand 播放器。"""
    _, panel = _make_panel("gif_export")
    frames = panel.GIF_PREVIEW_MAX_FRAMES
    budget = panel.GIF_PREVIEW_MEMORY_BUDGET

    # 预算内：120 帧 × 200×200 = 19MB（远低于预算）
    inside = {
        "transparent_index": 1, "frame_count": 120, "width": 200, "height": 200,
        "durations_ms": [40] * 120, "loop": 0,
    }
    assert 120 * 200 * 200 * 4 < budget
    assert panel._should_use_custom_gif_player(inside) is True
    # 帧数上限：尺寸小到内存不是瓶颈，只剩帧数判定
    assert panel._should_use_custom_gif_player(
        dict(inside, frame_count=frames + 1, width=10, height=10)
    ) is False
    # 内存上限：挑一个帧数不超、但 RGBA 估算超预算的尺寸
    side = int((budget / 4 / 64) ** 0.5) + 8  # 64 帧 × side² × 4 > budget
    heavy = {"transparent_index": 1, "frame_count": 64, "width": side, "height": side,
             "durations_ms": [40] * 64, "loop": 0}
    assert 64 * side * side * 4 > budget
    assert panel._should_use_custom_gif_player(heavy) is False
    # 无透明索引 → 一律 QMovie（0 帧/坏数据也不崩）
    assert panel._should_use_custom_gif_player(dict(inside, transparent_index=None)) is False
    assert panel._should_use_custom_gif_player(None) is False


# ---------------------------------------------------------------------------
# 原生出帧的时间轴：累计到期时刻（ADR-0148/ADR-0149）
# ---------------------------------------------------------------------------


@pytest.mark.decision("148", "149")
def test_native_schedule_advances_on_fixed_timeline() -> None:
    """到期时刻只按帧延迟前进：早到等、迟到立即补拍、落后超过一帧才重同步。"""
    due, wait = next_delay_ms(1000.0, 1000.0, 16.0)
    assert (due, wait) == (1016.0, 16)

    # 迟到 5ms（例如定时器粒度/回调开销吃掉了一部分等待）：立即补拍，时刻仍按 16ms 前进
    due, wait = next_delay_ms(1016.0, 1021.0, 16.0)
    assert due == 1032.0 and wait == 11

    # 迟到到「已经过了下一拍」：wait 归零，不叠加整帧
    due, wait = next_delay_ms(1016.0, 1040.0, 16.0)
    assert due == 1032.0 and wait == 0

    # 落后超过一整帧（卡顿/断点）：重同步为 now + delay，避免长尾追帧空转
    due, wait = next_delay_ms(1016.0, 2000.0, 16.0)
    assert due == 2016.0 and wait == 16


@pytest.mark.slow
@pytest.mark.decision("148", "149")
def test_apng_player_keeps_rate_when_each_tick_costs_most_of_frame(qt_app, tmp_path):
    """每拍回调耗时 12ms 时仍按 16ms 时间轴出帧（不把回调开销叠加成 28ms）。

    回归：CI 上 ``test_apng_player_without_limit_plays_native_rate`` 实测 33 拍/秒——
    「回调结束后再 start(帧延迟)」会把 12ms 开销与系统定时器网格叠加成两倍帧长。
    基准取**同样带 12ms 开销的裸定时器**（ADR-0149 口径：同进程、同间隔、同工作量），
    所以断言随机器速度平移，量的是调度而不是机器。
    本机实测：旧写法 37 拍/秒、新写法 63 拍/秒（基准 62）。
    """
    path = _fast_apng(tmp_path / "slow_tick.apng", count=60, duration=16)

    def busy_tick(ticks: list[int]) -> None:
        ticks.append(1)
        deadline = time.perf_counter() + 0.012
        while time.perf_counter() < deadline:
            pass

    baseline_ticks: list[int] = []
    baseline_timer = QtCore.QTimer()
    baseline_timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
    baseline_timer.setInterval(16)
    baseline_timer.timeout.connect(lambda: busy_tick(baseline_ticks))
    baseline_timer.start()
    _spin(1000)
    baseline_timer.stop()

    seen: list[int] = []
    player = ApngPreviewPlayer()
    assert player.start(str(path), lambda raw, w, h: busy_tick(seen)) is True
    _spin(1000)
    player.stop()

    assert len(seen) >= 20, f"播放应持续出帧（实际 {len(seen)}）"
    assert len(seen) >= 0.8 * len(baseline_ticks), (
        f"带工作量的出帧慢于同等工作的裸定时器（播放 {len(seen)} vs 基准 {len(baseline_ticks)}）"
    )

