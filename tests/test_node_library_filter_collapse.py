"""节点库关键字过滤与分类折叠（ADR-0172、ADR-0191）。

覆盖：
- 关键字过滤：标题子串、空白分词 AND、忽略大小写；无匹配 → 空态提示；
- 默认全部折叠（ADR-0191，不持久化展开状态）；会话内展开/收起只记内存；
- 过滤期间命中的分类强制展开、无命中整组隐藏；清空后按会话内状态还原；
- 「全部折叠 / 全部展开」按钮：一键切换、文案随状态切换、过滤期间禁用；
- 新窗口始终默认全折叠，且不写 settings（library/collapsed_categories 已移除）；
- 过滤隐藏当前 hover 按钮时，帮助面板的 hover 跟踪清零；
- 过滤框 Esc 清空。

QApplication 必须先于任何节点定义实例化（offscreen）。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui

pytestmark = pytest.mark.decision("172", "191")

# 67 个旧节点按钮 + 取尺寸（ADR-0202）+ 背景框按钮 = 69。
BUTTON_TOTAL = 69


@pytest.fixture()
def window(make_window, tmp_path):
    """函数级窗口（ADR-0177 共享工厂）：本模块要建第二个窗口验证不持久化。"""
    from gif_node_studio.ui.settings_manager import SettingsManager

    return make_window(SettingsManager(str(tmp_path / "settings.ini")))


def _all_buttons(window):
    return [button for buttons in window.node_category_buttons.values() for button in buttons]


def _visible_titles(window):
    return {button.text() for button in _all_buttons(window) if button.isVisibleTo(window)}


def _section(window, name: str):
    for category, section in window.node_category_sections.items():
        if category.value == name:
            return section
    raise AssertionError(f"节点库缺少分类：{name}")


def test_initial_state_all_collapsed(window):
    """启动默认全部折叠，按钮文案为「全部展开」（ADR-0191）。"""
    from gif_node_studio.nodes.definitions import NodeCategory

    assert window.library_filter.text() == ""
    assert len(window.node_category_sections) == len(NodeCategory)
    assert all(not section.is_expanded() for section in window.node_category_sections.values())
    assert len(_all_buttons(window)) == BUTTON_TOTAL
    assert _visible_titles(window) == set()
    assert window.library_empty_label.isHidden()
    assert window.library_collapse_all_button.text() == "全部展开"


def test_filter_keeps_only_title_matches(window):
    # ADR-0180 起语料 = 标题 + keywords：期望集按 matches_query 计算（口径唯一实现）。
    from gif_node_studio.nodes.definitions import matches_query

    window.library_filter.setText("合成")
    expected = {button.text() for button in _all_buttons(window) if matches_query(button.definition, "合成")}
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


def test_clearing_filter_restores_collapsed_default(window):
    window.library_filter.setText("合成")
    assert 0 < len(_visible_titles(window)) < BUTTON_TOTAL
    window.library_filter.clear()
    # 默认全折叠：分类可见但都收起，清空过滤后回到折叠状态
    assert not any(section.isHidden() for section in window.node_category_sections.values())
    assert all(not section.is_expanded() for section in window.node_category_sections.values())
    assert _visible_titles(window) == set()
    assert window.library_empty_label.isHidden()
    # 「全部展开」可展开全部 69 个按钮
    window.library_collapse_all_button.click()
    assert len(_visible_titles(window)) == BUTTON_TOTAL


def test_filter_expands_matching_category_and_restores_session_state(window):
    section = _section(window, "画面处理")
    assert not section.is_expanded() and section.content.isHidden()
    # 用户在会话内展开该分类
    section.header.click()
    assert section.is_expanded()

    title = window.node_category_buttons[
        next(cat for cat in window.node_category_buttons if cat.value == "画面处理")
    ][0].text()
    window.library_filter.setText(title)
    assert section.is_expanded(), "过滤命中时折叠的分类应强制展开"
    assert section.isVisibleTo(window)
    assert title in _visible_titles(window)

    window.library_filter.clear()
    assert section.is_expanded(), "清空关键字后应恢复会话内展开状态"
    # 未在会话内展开的分类仍保持折叠
    other = _section(window, "输入")
    assert not other.is_expanded()


def test_filter_does_not_pollute_session_state_for_collapsed_category(window):
    section = _section(window, "画面处理")
    assert not section.is_expanded()
    title = window.node_category_buttons[
        next(cat for cat in window.node_category_buttons if cat.value == "画面处理")
    ][0].text()
    window.library_filter.setText(title)
    assert section.is_expanded(), "过滤命中强制展开"
    window.library_filter.clear()
    assert not section.is_expanded(), "清空关键字后恢复会话内折叠状态（过滤不改写）"


def test_new_window_defaults_collapsed_and_settings_not_written(window, make_window):
    """展开状态不持久化：新窗口仍全折叠，settings 不再写 library/collapsed_categories。"""
    from gif_node_studio.ui.settings_manager import SettingsManager

    section = _section(window, "画面处理")
    section.header.click()
    assert section.is_expanded()
    assert not hasattr(window.settings, "library_collapsed_categories")

    w2 = make_window(SettingsManager(str(window.settings.path)))
    assert all(not item.is_expanded() for item in w2.node_category_sections.values())
    raw = SettingsManager(str(window.settings.path))
    assert "library/collapsed_categories" not in raw._settings.allKeys()


def test_collapse_all_button_toggles_everything(window):
    button = window.library_collapse_all_button
    # 默认全折叠 → 文案「全部展开」
    assert button.text() == "全部展开"
    button.click()
    assert button.text() == "全部折叠"
    assert all(section.is_expanded() for section in window.node_category_sections.values())
    assert len(_visible_titles(window)) == BUTTON_TOTAL

    button.click()
    assert button.text() == "全部展开"
    assert all(not section.is_expanded() for section in window.node_category_sections.values())
    assert all(section.content.isHidden() for section in window.node_category_sections.values())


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
    assert _visible_titles(window) == set()


def test_filter_resets_hover_tracking_when_hovered_button_hidden(window):
    """过滤后隐藏的旧当前项必须被换掉：ADR-0180 起当前项重置为第一个可见按钮。"""
    target = next(button for button in _all_buttons(window) if button.text() == "GIF 合成")
    window._hovered_button = target
    window.library_filter.setText("视频输入")
    assert target.isHidden()
    assert window._hovered_button is not None
    assert not window._hovered_button.isHidden()
    assert window._hovered_button.text() == "视频输入"
