"""Regression tests for: 主窗口菜单栏（QMenuBar）与 TOOLBAR 精简的解耦。

- MENUBAR 复用与右键菜单/工具栏**同一** QAction（_action_for_key 解析）。
- 从 ``TOOLBAR`` 移除某动作键（如 cache.clear）而 ``MENUBAR`` 仍引用时，
  MainWindow 不应 AttributeError：纯工具栏动作的别名属性必须按需物化，
  而不是仅由 TOOLBAR 成员资格决定（修复前 _action_for_key 直接
  ``getattr(self, adef.alias)``，未进工具栏的动作别名从未 setattr → 崩溃）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtWidgets


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


def make_window(tmp_path):
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    return MainWindow(
        workspace=str(tmp_path),
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )


# cache.clear 已移出 TOOLBAR（仅 MENUBAR「工具」引用），不再是「纯工具栏动作」，
# 该场景由仍在 TOOLBAR 的 settings/bg.toggle 覆盖。
PURE_TOOLBAR_KEYS_IN_MENUBAR = ["settings", "bg.toggle"]


@pytest.mark.parametrize("removed_key", PURE_TOOLBAR_KEYS_IN_MENUBAR)
def test_remove_toolbar_key_keeps_menubar_action(monkeypatch, qapp, tmp_path, removed_key):
    """纯工具栏动作从 TOOLBAR 移除、仍留在 MENUBAR：窗口可构建、菜单项存在。"""
    from anime_gif_node_studio.actions import ACTIONS
    from anime_gif_node_studio.ui import TOOLBAR, MainWindow

    assert removed_key in TOOLBAR  # 测试前提：该键原本在工具栏布局里
    label = ACTIONS[removed_key].label
    monkeypatch.setattr(
        "anime_gif_node_studio.ui.TOOLBAR",
        [key for key in TOOLBAR if key != removed_key],
    )

    window = make_window(tmp_path)
    try:
        # 别名按需物化：工具栏没有该按钮，但菜单栏引用使其存在。
        assert getattr(window, ACTIONS[removed_key].alias) is not None
        # 工具栏不再包含该按钮。
        toolbar = next(
            tb for tb in window.findChildren(QtWidgets.QToolBar)
            if tb.windowTitle() == "方案与运行"
        )
        toolbar_labels = [a.text() for a in toolbar.actions() if not a.isSeparator()]
        assert label not in toolbar_labels
        # 菜单栏仍包含该项（复用同一 QAction）。
        menu_labels = []
        top_actions = list(window.menuBar().actions())  # 持有引用防 shiboken GC
        for top_action in top_actions:
            menu = top_action.menu()
            if menu is None:
                continue
            menu_labels.extend(
                a.text() for a in list(menu.actions()) if not a.isSeparator()
            )
        assert label in menu_labels
    finally:
        window.worker.shutdown()
