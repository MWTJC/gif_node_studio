"""节点库关键字过滤与分类折叠（ADR-0172）。

覆盖：
- 关键字过滤：标题子串、空白分词 AND、忽略大小写；无匹配 → 空态提示；清空 → 全部恢复；
- 过滤期间命中的分类强制展开、无命中整组隐藏；折叠记忆（settings）不被过滤改写；
- 用户点组头切换折叠 → 写 settings（library/collapsed_categories），新窗口按记忆恢复；
- 「全部折叠 / 全部展开」按钮：一键切换、文案随状态切换、过滤期间禁用；
- 过滤隐藏当前 hover 按钮时，帮助面板的 hover 跟踪清零（不残留不可见按钮的说明）；
- 过滤框 Esc 清空。

QApplication 必须先于任何节点定义实例化（offscreen）。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui, QtWidgets

pytestmark = pytest.mark.decision("172")


@pytest.fixture(scope="module")
def qt_app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _make_window(settings_path: Path):
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    workspace = settings_path.parent / "cache"
    window = ui_module.MainWindow(
        workspace=str(workspace),
        settings=SettingsManager(str(settings_path)),
    )
    return window


@pytest.fixture()
def window(qt_app, tmp_path):
    w = _make_window(tmp_path / "settings.ini")
    try:
        yield w
    finally:
        w.worker.shutdown()
        w.close()


def _all_buttons(window):
    return [button for buttons in window.node_category_buttons.values() for button in buttons]


def _visible_titles(window):
    return {button.text() for button in _all_buttons(window) if button.isVisibleTo(window)}


def _section(window, name: str):
    for category, section in window.node_category_sections.items():
        if category.value == name:
            return section
    raise AssertionError(f"节点库缺少分类：{name}")


def test_initial_state_shows_every_button_expanded(window):
    from gif_node_studio.nodes.definitions import NodeCategory

    assert window.library_filter.text() == ""
    assert len(window.node_category_sections) == len(NodeCategory)
    assert all(section.is_expanded() for section in window.node_category_sections.values())
    assert len(_all_buttons(window)) == 63
    assert len(_visible_titles(window)) == 63
    assert window.library_empty_label.isHidden()
    assert window.library_collapse_all_button.text() == "全部折叠"


def test_filter_keeps_only_title_matches(window):
    window.library_filter.setText("合成")
    expected = {button.text() for button in _all_buttons(window) if "合成" in button.text()}
    assert _visible_titles(window) == expected
    assert 0 < len(expected) < len(_all_buttons(window))
    # 无命中的分类整组隐藏，有命中的分类保持可见且展开
    for category, section in window.node_category_sections.items():
        has_hit = any(button.isVisibleTo(window) for button in window.node_category_buttons[category])
        assert section.isHidden() is (not has_hit), f"分类「{category.value}」整组可见性与命中不一致"
        if has_hit:
            assert section.is_expanded()


def test_filter_is_case_insensitive_and_multi_token_and(window):
    window.library_filter.setText("gif 合成")
    titles = [button.text() for button in _all_buttons(window)]
    expected = {t for t in titles if "gif" in t.lower() and "合成" in t}
    assert _visible_titles(window) == expected
    # 多词 = 全部命中：结果不多于任一单词的结果
    single = _visible_titles(window)
    window.library_filter.setText("GIF")
    assert single <= _visible_titles(window)
    window.library_filter.setText("合成")
    assert single <= _visible_titles(window)


def test_filter_no_match_shows_empty_state(window):
    window.library_filter.setText("没有这个节点xyz")
    assert not _visible_titles(window)
    assert all(section.isHidden() for section in window.node_category_sections.values())
    assert not window.library_empty_label.isHidden()


def test_clearing_filter_restores_every_button(window):
    window.library_filter.setText("合成")
    assert len(_visible_titles(window)) < 63
    window.library_filter.clear()
    assert len(_visible_titles(window)) == 63
    assert not any(section.isHidden() for section in window.node_category_sections.values())
    assert window.library_empty_label.isHidden()


def test_filter_expands_matching_category_and_restores_collapsed_after_clear(window):
    from gif_node_studio.ui.settings_manager import SettingsManager

    section = _section(window, "画面处理")
    section.header.click()
    assert not section.is_expanded()
    assert section.content.isHidden()

    title = window.node_category_buttons[
        next(cat for cat in window.node_category_buttons if cat.value == "画面处理")
    ][0].text()
    window.library_filter.setText(title)
    assert section.is_expanded(), "过滤命中时折叠的分类应强制展开"
    assert section.isVisibleTo(window)
    assert title in _visible_titles(window)
    # 过滤不改写折叠记忆
    assert SettingsManager(str(window.settings.path)).library_collapsed_categories() == {"画面处理"}

    window.library_filter.clear()
    assert not section.is_expanded(), "清空关键字后应恢复过滤前的折叠状态"
    assert section.content.isHidden()


def test_user_toggle_writes_settings_and_new_window_restores(window, tmp_path):
    section = _section(window, "画面处理")
    section.header.click()
    assert not section.is_expanded()
    assert window.settings.library_collapsed_categories() == {"画面处理"}

    # 新窗口读同一设置文件 → 按记忆恢复折叠
    w2 = _make_window(window.settings.path)
    try:
        restored = _section(w2, "画面处理")
        assert not restored.is_expanded()
        assert restored.content.isHidden()
        others = [
            s for cat, s in w2.node_category_sections.items() if cat.value != "画面处理"
        ]
        assert all(s.is_expanded() for s in others)
    finally:
        w2.worker.shutdown()
        w2.close()


def test_collapse_all_button_collapses_everything_and_persists(window):
    from gif_node_studio.nodes.definitions import NodeCategory

    button = window.library_collapse_all_button
    assert button.text() == "全部折叠"
    button.click()
    assert button.text() == "全部展开"
    assert all(not section.is_expanded() for section in window.node_category_sections.values())
    assert all(section.content.isHidden() for section in window.node_category_sections.values())
    assert window.settings.library_collapsed_categories() == {c.value for c in NodeCategory}

    button.click()
    assert button.text() == "全部折叠"
    assert all(section.is_expanded() for section in window.node_category_sections.values())
    assert window.settings.library_collapsed_categories() == frozenset()


def test_collapse_all_button_disabled_while_filtering(window):
    window.library_filter.setText("合成")
    assert not window.library_collapse_all_button.isEnabled()
    window.library_filter.clear()
    assert window.library_collapse_all_button.isEnabled()


def test_esc_clears_the_filter(window):
    window.library_filter.setText("合成")
    assert _visible_titles(window)
    event = QtGui.QKeyEvent(
        QtCore.QEvent.Type.KeyPress,
        QtCore.Qt.Key.Key_Escape,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    window.library_filter.keyPressEvent(event)
    assert window.library_filter.text() == ""
    assert len(_visible_titles(window)) == 63


def test_filter_resets_hover_tracking_when_hovered_button_hidden(window):
    target = next(button for button in _all_buttons(window) if button.text() == "GIF 合成")
    window._hovered_button = target
    window.library_filter.setText("视频输入")
    assert target.isHidden()
    assert window._hovered_button is None
