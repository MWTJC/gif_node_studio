"""自动保存特性（ADR-0131）回归测试。

覆盖：
- 设置：默认 10 分钟开启 / 0 = 关闭 / 钳制 [0, 120] / autosave_path 与设置文件同目录；
- MainWindow 定时器：间隔 > 0 启动、0 停止；
- 定时器触发（_autosave_tick）：仅方案脏（有节点且未保存）时写盘，空画布不写；
- 正式保存（_write_session）后自动保存副本被清理；
- 启动恢复：prompt_autosave_restore —— 无残留直接返回 / 恢复（载入并视为未保存
  草稿、清理副本）/ 不恢复（删除副本）；_load_autosave 载入与清理；
- 正常退出（closeEvent）清理自动保存文件；
- 设置对话框「自动保存间隔」行：显示当前值、变更即保存。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets

pytestmark = pytest.mark.decision("131")


@pytest.fixture(scope="module")
def qt_app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


@pytest.fixture(scope="module")
def settings():
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = Path(tempfile.mkdtemp(prefix="agif_autosave_"))
    return SettingsManager(str(tmp / "settings.ini"))


@pytest.fixture(scope="module")
def window(qt_app, settings):
    from gif_node_studio.ui import ui as ui_module

    tmp = Path(tempfile.mkdtemp(prefix="agif_autosave_win_"))
    win = ui_module.MainWindow(
        workspace=str(tmp / "cache"),
        settings=settings,
    )
    yield win
    win.worker.shutdown()


@pytest.fixture(autouse=True)
def _clean_autosave(window, settings):
    """每个用例前清理画布/自动保存副本、恢复默认间隔，避免用例间串扰。"""
    from gif_node_studio.nodes.node_base import StudioNode
    from gif_node_studio.ui.ui import release_previews

    nodes = [node for node in window.graph.all_nodes() if isinstance(node, StudioNode)]
    release_previews(nodes)
    for node in nodes:
        window.backend.for_node(node.id).clear_cache()
        window.panels.pop(node.id, None)
    window.graph.clear_session()
    window._session_path = None
    window._clean_undo_pos = None
    window._remove_autosave()
    settings.set_autosave_interval_min(settings.DEFAULT_AUTOSAVE_INTERVAL_MIN)
    yield


def _add_node(window) -> None:
    """经 NodeGraphQt 工厂创建真实节点并绑定面板（与 load_preset 相同路径）。"""
    node = window.graph.create_node("anime_gif.BrightnessNode")
    window._on_node_created(node)
    window._bind_node(node)


def test_settings_default_clamp_and_path(settings):
    assert settings.autosave_interval_min() == 10  # 默认 10 分钟开启
    settings.set_autosave_interval_min(0)
    assert settings.autosave_interval_min() == 0  # 0 = 关闭
    settings.set_autosave_interval_min(500)
    assert settings.autosave_interval_min() == 120  # 钳制上限
    settings.set_autosave_interval_min(-3)
    assert settings.autosave_interval_min() == 0  # 钳制下限
    settings.set_autosave_interval_min(10)
    assert settings.autosave_path().parent == settings.path.parent
    settings.reset()
    assert settings.autosave_interval_min() == settings.DEFAULT_AUTOSAVE_INTERVAL_MIN


def test_timer_follows_interval(window, settings):
    settings.set_autosave_interval_min(5)
    window._apply_autosave_settings()
    assert window._autosave_timer.isActive()
    settings.set_autosave_interval_min(0)
    window._apply_autosave_settings()
    assert not window._autosave_timer.isActive()


def test_tick_writes_only_when_dirty(window, settings):
    # 空画布恒干净：触发不写。
    window._autosave_tick()
    assert not settings.autosave_path().exists()

    # 有节点（未保存）→ 写盘，内容为合法节点方案 JSON。
    _add_node(window)
    assert window._session_dirty
    window._autosave_tick()
    path = settings.autosave_path()
    assert path.is_file()
    with open(path, "r", encoding="utf-8") as file_in:
        data = json.load(file_in)
    assert data.get("nodes")  # 至少有一个节点

    # 再次触发（仍脏）→ 覆盖写（文件仍在）。
    window._autosave_tick()
    assert path.is_file()


def test_save_removes_autosave(window, settings, tmp_path):
    _add_node(window)
    window._autosave_tick()
    assert settings.autosave_path().exists()
    window._write_session(tmp_path / "real.json")
    assert not settings.autosave_path().exists()  # 正式保存后副本清理


def test_load_autosave_restores_and_cleans(window, settings):
    _add_node(window)
    window._write_autosave()
    path = settings.autosave_path()
    assert path.is_file()

    # 载入前清空画布（模拟启动时的空画布）。
    window.graph.clear_session()
    window._session_path = None
    window._clean_undo_pos = None

    assert window._load_autosave(path) is True
    assert settings.autosave_path().exists() is False  # 恢复完成即清理副本
    assert window._session_path is None  # 恢复内容视为未保存草稿
    assert window._session_dirty is True


def test_prompt_restore_no_file_returns_false(window, monkeypatch):
    called = []

    def _boom(*_args, **_kwargs):
        called.append(True)
        raise AssertionError("无自动保存文件时不应弹窗")

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", staticmethod(_boom))
    assert window.prompt_autosave_restore() is False
    assert not called


def test_prompt_restore_yes(window, settings, monkeypatch):
    _add_node(window)
    window._write_autosave()
    path = settings.autosave_path()
    assert path.is_file()

    monkeypatch.setattr(
        QtWidgets.QMessageBox, "question",
        staticmethod(lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes),
    )
    assert window.prompt_autosave_restore() is True
    assert not settings.autosave_path().exists()
    assert len(window.graph.all_nodes()) == 1
    assert window._session_dirty is True


def test_prompt_restore_no_deletes(window, settings, monkeypatch):
    _add_node(window)
    window._write_autosave()
    path = settings.autosave_path()
    assert path.is_file()

    monkeypatch.setattr(
        QtWidgets.QMessageBox, "question",
        staticmethod(lambda *a, **k: QtWidgets.QMessageBox.StandardButton.No),
    )
    assert window.prompt_autosave_restore() is False
    assert not settings.autosave_path().exists()  # 「不恢复」删除副本
    # 画布内容不变（不恢复 ≠ 清空画布；启动场景下画布本为空）。
    assert len(window.graph.all_nodes()) == 1


def test_settings_dialog_autosave_row(qt_app, settings):
    from gif_node_studio.ui.settings_manager import SettingsDialog

    dialog = SettingsDialog(settings)
    try:
        assert dialog.autosave_interval_spin.value() == settings.autosave_interval_min()
        dialog._on_autosave_interval_changed(0)
        assert settings.autosave_interval_min() == 0
    finally:
        dialog.deleteLater()


def test_close_event_removes_autosave(window, settings):
    """正常退出（closeEvent 通过）清理自动保存文件（须在用例末尾执行：
    closeEvent 会关闭 worker，之后的用例不能再跑）。"""
    _add_node(window)
    window._write_autosave()
    assert settings.autosave_path().exists()
    # 画布有节点且未保存 → 关闭会弹未保存确认；放行关闭（模拟「放弃」）。
    original_confirm = window._confirm_unsaved_changes
    window._confirm_unsaved_changes = lambda _action: True
    try:
        window.close()
    finally:
        window._confirm_unsaved_changes = original_confirm
    assert not settings.autosave_path().exists()
