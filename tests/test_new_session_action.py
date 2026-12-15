"""「新建方案」文案与状态测试（ADR-0157）。

覆盖：
- 动作标签为「新建方案…」；
- 脏方案分支传给保存确认的动作名为「新建方案」；
- 干净且有内容分支的确认框标题/正文为新建语义（不残留「清空」）；
- 执行后画布清空、会话路径解绑、状态栏提示「已新建方案」。
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets

pytestmark = pytest.mark.decision("157")


@pytest.fixture(scope="module")
def qt_app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def window(qt_app, tmp_path_factory):
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = tmp_path_factory.mktemp("new_session")
    settings = SettingsManager(str(tmp / "settings.ini"))
    win = ui_module.MainWindow(workspace=str(tmp / "cache"), settings=settings)
    yield win
    win.worker.shutdown()


def _add_node(window) -> None:
    node = window.graph.create_node("anime_gif.BrightnessNode")
    window._on_node_created(node)
    window._bind_node(node)


def _studio_nodes(window):
    from gif_node_studio.nodes.node_base import StudioNode

    return [node for node in window.graph.all_nodes() if isinstance(node, StudioNode)]


def test_file_clear_action_label_is_new_session():
    from gif_node_studio.ui.actions import ACTIONS

    assert ACTIONS["file.clear"].label == "新建方案…"


def test_new_session_dirty_branch_passes_new_session_action(window, monkeypatch):
    """脏方案：保存确认收到的动作文本是「新建方案」，执行后解绑会话并清空画布。"""
    _add_node(window)
    window._session_path = "C:/tmp/some_session.json"
    captured = {}

    def fake_confirm(action_text):
        captured["action"] = action_text
        return True

    monkeypatch.setattr(window, "_confirm_unsaved_changes", fake_confirm)
    window.clear_session_prompt()

    assert captured["action"] == "新建方案"
    assert _studio_nodes(window) == []
    assert window._session_path is None
    assert "新建" in window.statusBar().currentMessage()


def test_new_session_clean_branch_dialog_wording(window, monkeypatch):
    """干净有内容：确认框标题与正文为新建语义，不出现「清空」。"""
    _add_node(window)
    window.graph.clear_session()  # 防止脏状态进入保存确认分支
    from gif_node_studio.nodes.node_base import StudioNode

    assert not [n for n in window.graph.all_nodes() if isinstance(n, StudioNode)]
    window._session_path = "C:/tmp/some_session.json"
    _add_node(window)
    window._clean_undo_pos = (window.graph.undo_stack().count(), window.graph.undo_stack().index())
    captured = {}

    def fake_question(parent, title, text, *args, **kwargs):
        captured["title"] = title
        captured["text"] = text
        return QtWidgets.QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", fake_question)
    window.clear_session_prompt()

    assert captured["title"] == "新建方案"
    assert "新建" in captured["text"] and "清空" not in captured["text"]
    assert _studio_nodes(window) == []
    assert window._session_path is None
