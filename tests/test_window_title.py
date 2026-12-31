"""窗口标题显示当前方案名（+ 未保存标记 *），ADR-0204。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtWidgets

pytestmark = pytest.mark.decision("204")


def test_title_tracks_scheme_name_and_dirty_star(make_window, tmp_path, monkeypatch):
    window = make_window()
    assert window.windowTitle() == "GIF Node Studio"

    node = window.create_node("blank_sequence")
    assert window.windowTitle() == "GIF Node Studio *"  # 未保存且有内容

    target = tmp_path / "我的方案.json"
    window._write_session(target)
    assert window.windowTitle() == "我的方案 - GIF Node Studio"  # 保存后去星

    node.set_property("img_width", 64)
    assert window.windowTitle() == "我的方案 * - GIF Node Studio"  # 再改动加星

    window.save_preset()  # 已有会话路径 → 静默覆盖
    assert window.windowTitle() == "我的方案 - GIF Node Studio"

    # 新建方案（干净有内容 → 普通确认）→ 标题回到基础名、无星
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "question",
        lambda *args, **kwargs: QtWidgets.QMessageBox.StandardButton.Yes,
    )
    window.clear_session_prompt()
    assert window.windowTitle() == "GIF Node Studio"


def test_title_shows_loaded_scheme_name(make_window, tmp_path, monkeypatch):
    source = make_window()
    source.create_node("blank_sequence")
    path = tmp_path / "示例方案.json"
    source._write_session(path)

    window = make_window()
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(path), "节点方案 (*.json)"),
    )
    window.load_preset()
    assert window.windowTitle() == "示例方案 - GIF Node Studio"
