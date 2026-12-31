"""节点库鼠标悬停不得滚动列表（ADR-0196）。

背景：节点库「当前项」鼠标 hover 与键盘 ↑↓ 共用 ``_set_library_active``，原来
每条路径都调用 ``library_scroll.ensureWidgetVisible(button)``。列表滚到中间时，
视口顶部常有一行被裁掉一半；鼠标从检索框滑进列表压在那一行上 → ensureWidgetVisible
把它滚到完整可见 → 滚动内容后光标下的行变了 → 触发另一行 hover → 再滚……形成
向上漂移的自激循环（用户实测：在搜索框与节点列表之间来回滑动，列表一直往上滚）。

修复：滚动只属于键盘路径（``ensure_visible=True``：↑↓ 移动当前项、过滤结果
重置当前项）；hover 只换高亮与说明面板，不动滚动位置。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from gif_node_studio.nodes.definitions import NodeCategory

pytestmark = pytest.mark.decision("196")


class _ScrollSpy:
    """替身滚动区：只记录 ensureWidgetVisible 调用（不真的滚动）。"""

    def __init__(self):
        self.calls = []

    def ensureWidgetVisible(self, button):
        self.calls.append(button)


def _first_button(window):
    category = next(iter(NodeCategory))
    return window.node_category_buttons[category][0]


def _expand_all(window):
    if window._all_library_categories_collapsed():
        window._on_library_collapse_all_clicked()


def test_hover_does_not_scroll_library(make_window):
    window = make_window()
    _expand_all(window)
    spy = _ScrollSpy()
    window.library_scroll = spy
    category = next(iter(NodeCategory))
    first, second = window.node_category_buttons[category][:2]

    window._on_library_hover(first)
    window._on_library_hover(second)
    window._on_library_hover(second)  # 同一按钮重复进入（早期 return 分支）
    window._on_library_leave()

    assert spy.calls == [], f"hover/leave 不应滚动列表，实得 {len(spy.calls)} 次 ensureWidgetVisible"


def test_keyboard_move_scrolls_active_button_into_view(make_window):
    window = make_window()
    _expand_all(window)
    spy = _ScrollSpy()
    window.library_scroll = spy

    window._move_library_active(1)
    active = window._hovered_button
    assert active is not None
    assert spy.calls and spy.calls[-1] is active, "↑↓ 移动当前项必须滚动到当前项"

    before = len(spy.calls)
    window._move_library_active(1)
    assert len(spy.calls) == before + 1
    assert spy.calls[-1] is window._hovered_button


def test_filter_reset_scrolls_first_match_into_view(make_window):
    window = make_window()
    _expand_all(window)
    spy = _ScrollSpy()
    window.library_scroll = spy

    window.library_filter.setText("序列")
    visible = window._visible_library_buttons()
    assert visible
    assert window._hovered_button is visible[0]
    assert spy.calls and spy.calls[-1] is visible[0], "过滤结果重置当前项应滚到首个命中"

    spy.calls.clear()
    window.library_filter.setText("")
    assert window._hovered_button is None
    assert spy.calls == []
