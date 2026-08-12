"""回归测试：底部状态栏继承重写（StatusBar）。

- 调用方未指定持续时间（timeout=0）→ 统一按 3Hz 闪烁 3 下（约 1 秒），
  随后把原消息持续显示 5 秒（HOLD_MS）后自动清除（不再显示「持续处理」）；
- 调用方指定了持续时间 → 按 QStatusBar 原语义直接显示并自动清除；
- MainWindow 使用 StatusBar 子类。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtTest, QtWidgets

from anime_gif_node_studio.ui import MainWindow, StatusBar


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


@pytest.fixture(autouse=True)
def fast_flash(qapp):
    """把闪烁/持续显示时长压缩到几十毫秒，避免真实 3Hz/5s 的等待。"""
    original = (StatusBar.FLASH_HZ, StatusBar.FLASH_COUNT, StatusBar.HOLD_MS)
    StatusBar.FLASH_HZ = 50          # 每拍 10ms
    StatusBar.FLASH_COUNT = 3
    StatusBar.HOLD_MS = 200          # 闪烁后原消息持续 200ms
    yield
    StatusBar.FLASH_HZ, StatusBar.FLASH_COUNT, StatusBar.HOLD_MS = original


def test_main_window_uses_status_bar_subclass(qapp, tmp_path):
    from anime_gif_node_studio.settings_manager import SettingsManager

    window = MainWindow(
        workspace=str(tmp_path),
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )
    try:
        assert isinstance(window.statusBar(), StatusBar)
    finally:
        window.worker.shutdown()


def test_show_message_with_timeout_passes_through(qapp):
    bar = StatusBar()
    bar.showMessage("短消息", 100)
    assert bar.currentMessage() == "短消息"
    assert bar._flash_timer.isActive() is False  # 指定了持续时间不进入闪烁
    QtTest.QTest.qWait(250)
    assert bar.currentMessage() == ""  # 超时后自动清除


def test_show_message_without_timeout_flashes_then_holds_original(qapp):
    bar = StatusBar()
    bar.showMessage("临时消息")
    assert bar.currentMessage() == "临时消息"  # 先亮起
    assert bar._flash_timer.isActive() is True  # 进入 3Hz 闪烁
    # 闪烁阶段：3 次 × 2 拍 × 10ms ≈ 60ms；等待后进入「保持原消息」阶段。
    QtTest.QTest.qWait(150)
    assert bar.currentMessage() == "临时消息"  # 闪烁结束后仍显示原消息（不再显示「持续处理」）
    # 原消息持续 200ms 后自动清除。
    QtTest.QTest.qWait(350)
    assert bar.currentMessage() == ""


def test_show_message_without_timeout_restarts_sequence(qapp):
    bar = StatusBar()
    bar.showMessage("第一次")
    assert bar._flash_timer.isActive() is True
    bar.showMessage("第二次")
    assert bar.currentMessage() == "第二次"  # 新消息立即显示
    assert bar._flash_ticks == 0             # 闪烁计数已重置


def test_unstable_warning_label_toggles_on_signal(qapp, tmp_path):
    """faulthandler 不稳定信号 → 常驻红色警告显示；运行成功/保存后隐藏。"""
    from anime_gif_node_studio.settings_manager import SettingsManager

    window = MainWindow(
        workspace=str(tmp_path),
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )
    try:
        assert window._unstable_warning.isHidden()

        # 模拟 faulthandler 定时器线程发出不稳定通知（信号自动排队到 GUI 线程）。
        window.unstable_detected.emit("!!! 疑似卡死/不稳定：主线程超过 30s 未响应 !!!")
        qapp.processEvents()
        assert not window._unstable_warning.isHidden()
        assert window._unstable_warning.text() == "⚠ 软体不稳定！请注意保存！"
        assert "不稳定" in window.statusBar().currentMessage()

        # 再次通知不重复叠加（幂等显示）。
        window.unstable_detected.emit("again")
        qapp.processEvents()
        assert not window._unstable_warning.isHidden()

        # 隐藏后再次通知可重新显示（如后续又发生一次卡死）。
        window._unstable_warning.hide()
        window.unstable_detected.emit("x")
        qapp.processEvents()
        assert not window._unstable_warning.isHidden()
    finally:
        window.worker.shutdown()
