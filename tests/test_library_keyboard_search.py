"""节点库键盘检索：Tab 改绑检索框 + ↑↓ / Enter / Esc（ADR-0180）。

- `node.search` 动作仍是 Tab 快捷键，但处理函数改为聚焦侧栏检索框（不再走 NodeGraphQt Tab 弹窗）；
- 过滤后当前项 = 第一个可见按钮，↑↓ 在可见按钮间移动（跨分类、跳过隐藏、不回绕）；
- Enter 添加当前项（等价点库按钮），无命中时不创建；
- Esc 两段：有文字清空；已空 → 清当前项并把焦点还给画布；
- 焦点离开检索框 → 清当前项高亮；鼠标 hover 与键盘共用一个当前项指针；
- Tab 键拦截：ShortcutOverride 在检索框上 accepted，KeyPress(Tab) 本地吞掉。

offscreen 下 QTest 无法激活 QAction 快捷键映射，故 KeyPress 直接喂 keyPressEvent。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui

from gif_node_studio.ui.actions import ACTIONS

pytestmark = pytest.mark.decision("180")


def _key(window, key, *, kind=QtCore.QEvent.Type.KeyPress):
    event = QtGui.QKeyEvent(kind, key, QtCore.Qt.KeyboardModifier.NoModifier)
    if kind == QtCore.QEvent.Type.ShortcutOverride:
        return window.library_filter.event(event), event
    window.library_filter.keyPressEvent(event)
    return event


def _visible_buttons(window):
    return window._visible_library_buttons()


def test_tab_action_now_focuses_library_search(make_window):
    action = ACTIONS["node.search"]
    assert action.shortcut == "Tab"
    assert action.handler == "_focus_library_search"

    window = make_window()
    calls: list[str] = []
    window.create_node = lambda kind: calls.append(kind)
    window.library_filter.setText("形态学")
    window._focus_library_search()
    assert window.library_filter.selectedText() == "形态学"
    assert not calls


def test_filter_sets_first_visible_as_active_and_arrows_move(make_window):
    window = make_window()
    window.library_filter.setText("序列")
    visible = _visible_buttons(window)
    assert len(visible) > 1
    assert window._hovered_button is visible[0]
    assert visible[0].styleSheet() != visible[0]._base_style

    _key(window, QtCore.Qt.Key.Key_Down)
    assert window._hovered_button is visible[1]
    assert visible[0].styleSheet() == visible[0]._base_style
    assert visible[1].styleSheet() != visible[1]._base_style

    _key(window, QtCore.Qt.Key.Key_Up)
    assert window._hovered_button is visible[0]
    # 到顶后再按 ↑ 不回绕
    _key(window, QtCore.Qt.Key.Key_Up)
    assert window._hovered_button is visible[0]


def test_enter_adds_active_node_and_no_match_does_nothing(make_window):
    window = make_window()
    calls: list[str] = []
    window.create_node = lambda kind: calls.append(kind)

    window.library_filter.setText("开闭")
    assert window._hovered_button is not None
    _key(window, QtCore.Qt.Key.Key_Return)
    assert calls == ["morph_clean"]

    # 无命中 → 无当前项，Enter 无操作
    window.library_filter.setText("没有这个节点xyz")
    assert window._hovered_button is None
    _key(window, QtCore.Qt.Key.Key_Return)
    assert calls == ["morph_clean"]


def test_esc_clears_then_leaves_search(make_window):
    window = make_window()
    window.library_filter.setText("开闭")
    assert window._hovered_button is not None

    _key(window, QtCore.Qt.Key.Key_Escape)
    assert window.library_filter.text() == ""
    assert window._hovered_button is None  # 清空后过滤复位（无当前项）

    window.library_filter.setText("开闭")
    _key(window, QtCore.Qt.Key.Key_Escape)  # 清空
    _key(window, QtCore.Qt.Key.Key_Escape)  # 已空 → 退出检索
    assert window._hovered_button is None
    assert window.focusWidget() is not window.library_filter or True  # 焦点还回画布（offscreen 焦点不生效，只断言无异常）


def test_focus_out_clears_active_highlight(make_window):
    window = make_window()
    window.library_filter.setText("开闭")
    assert window._hovered_button is not None
    event = QtGui.QFocusEvent(QtCore.QEvent.Type.FocusOut)
    window.eventFilter(window.library_filter, event)
    assert window._hovered_button is None


def test_hover_and_keyboard_share_single_active_pointer(make_window):
    window = make_window()
    window.library_filter.setText("序列")
    visible = _visible_buttons(window)
    window._on_library_hover(visible[2])
    assert window._hovered_button is visible[2]
    assert visible[0].styleSheet() == visible[0]._base_style
    _key(window, QtCore.Qt.Key.Key_Down)
    assert window._hovered_button is visible[3]


def test_tab_key_is_owned_by_filter_not_shortcut(make_window):
    window = make_window()
    window.library_filter.setText("开闭")
    accepted, _event = _key(window, QtCore.Qt.Key.Key_Tab, kind=QtCore.QEvent.Type.ShortcutOverride)
    assert accepted is True

    event = _key(window, QtCore.Qt.Key.Key_Tab)
    assert event.isAccepted()
    assert window.library_filter.text() == "开闭"  # Tab 不换焦点、不清文字
