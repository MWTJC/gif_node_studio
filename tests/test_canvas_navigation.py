"""画布平移与「自动」快捷键回归测试（ADR-0175）。

结论口径：画布平移沿用 NodeGraphQt 内置 Alt+左键 / 中键（项目不做自定义按键 /
鼠标接管，空格临时抓手与中键前置拦截已回退）；「自动」由空格改绑 F5，空格不再绑定。

用例刻意做成「零残留」：不建顶层 StudioViewer、不 show 窗口、不做事件泵；MainWindow
在用例内现建现毁（shiboken6.delete）。整套无头测试里多留一个活着的 MainWindow 会把
后续模块的 MainWindow 构造推入段错误 —— master 上往同位置塞一个「只建隐藏 MainWindow」
的空模块即可复现，属套件既有脆弱点，所以本模块不背这个包袱。
"""

from __future__ import annotations

import inspect
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import shiboken6

from PySide6 import QtCore, QtGui, QtWidgets

from gif_node_studio.ui import studio_viewer
from gif_node_studio.ui.actions import ACTIONS

pytestmark = pytest.mark.decision("175")


@pytest.fixture(scope="module")
def qt_app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def window(qt_app, tmp_path_factory):
    """模块内一套 MainWindow（不显示）；模块结束确定性销毁（见模块 docstring）。"""
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = tmp_path_factory.mktemp("canvas_navigation")
    settings = SettingsManager(str(tmp / "settings.ini"))
    win = ui_module.MainWindow(workspace=str(tmp / "cache"), settings=settings)
    yield win
    win.worker.shutdown()
    win.close()
    shiboken6.delete(win)


def _space_key(kind, repeat=False):
    return QtGui.QKeyEvent(
        kind, QtCore.Qt.Key.Key_Space, QtCore.Qt.KeyboardModifier.NoModifier, " ", repeat, 1
    )


# --- 不重复造轮子：StudioViewer 不覆盖鼠标事件 / 不带空格平移接口 ---


def test_viewer_has_no_custom_mouse_event_overrides():
    for name in ("mousePressEvent", "mouseReleaseEvent", "mouseMoveEvent", "mouseDoubleClickEvent"):
        assert name not in studio_viewer.StudioViewer.__dict__, name


def test_viewer_has_no_space_pan_api():
    for name in ("space_pan_armed", "set_space_pan_armed", "is_editing_text"):
        assert not hasattr(studio_viewer.StudioViewer, name), name


# --- 「自动」改绑 F5；空格不再绑定、过滤器不再吞空格 ---


def test_auto_action_shortcut_is_f5():
    assert ACTIONS["auto"].shortcut == "F5"
    assert not any(
        "space" in str(adef.shortcut).lower()
        for adef in ACTIONS.values()
        if adef.shortcut is not None
    )


def test_event_filter_no_longer_handles_space_or_auto(window):
    """应用级过滤器只做 Paint 计数与 ShortcutOverride 放行，空格不被吞、不切自动。"""
    source = inspect.getsource(type(window).eventFilter)
    assert "Key_Space" not in source
    assert "auto_action" not in source
    assert window.eventFilter(window, _space_key(QtCore.QEvent.Type.KeyPress)) is False
    assert window.eventFilter(window, _space_key(QtCore.QEvent.Type.KeyRelease)) is False
    assert window.auto_action.isChecked() is False


def test_auto_toggles_through_action(window):
    assert window.auto_action.isChecked() is False
    window.auto_action.trigger()
    assert window.auto_action.isChecked() is True
    assert window.auto_mode is True
    window.auto_action.trigger()
    assert window.auto_action.isChecked() is False
    assert window.auto_mode is False
