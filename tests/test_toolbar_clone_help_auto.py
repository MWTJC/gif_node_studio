"""Regression tests for: 顶栏视图/克隆操作、节点说明悬停显示、自动模式键盘编辑暂停。

- 顶栏新增按钮：克隆 / 全选 / 适配选中 / 重置缩放 / 连线样式循环 / 背景网格循环 / 下游布局；
  连线样式与背景网格按 折线→直线→曲线、无→圆点→网格线 循环切换。
- 克隆当前选中节点（copy+paste 并重新绑定）：NodeGraphQt 的 paste 走 add_node，
  不触发 node_created，且面板/self.params 不同步 —— 克隆后必须参数一致、面板已绑定、
  状态为脏。
- 节点说明面板：鼠标滑过左侧节点库按钮显示对应说明；离开后回退到当前选中节点说明
  （无选中则默认文案）；创建节点后无需点击节点即可显示说明。
- 自动模式：节点内数值输入组件（spinbox/doublebox 等）正在被键盘编辑时暂停自动运行，
  焦点离开后再触发。
"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtWidgets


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


def test_toolbar_new_actions_exist_and_toggle(qapp, tmp_path):
    """顶栏包含 克隆/全选/适配选中/重置缩放/连线样式/背景网格/下游布局 按钮；切换函数可执行。"""
    window = make_window(tmp_path)
    try:
        for attr in (
            "clone_action",
            "select_all_action",
            "fit_to_selection_action",
            "reset_zoom_action",
            "pipe_toggle_action",
            "bg_toggle_action",
            "layout_down_action",
        ):
            action = getattr(window, attr)
            assert action is not None and action.text(), attr
        # 循环切换不崩溃且状态发生改变。
        from NodeGraphQt.constants import PipeLayoutEnum, ViewerEnum

        before_pipe = window.graph.pipe_style()
        window.toggle_pipe_style()
        after_pipe = window.graph.pipe_style()
        assert after_pipe in (
            PipeLayoutEnum.ANGLE.value,
            PipeLayoutEnum.STRAIGHT.value,
            PipeLayoutEnum.CURVED.value,
        )
        assert after_pipe != before_pipe or before_pipe not in (0, 1, 2)

        before_grid = window.graph.scene().grid_mode
        window.toggle_grid_mode()
        after_grid = window.graph.scene().grid_mode
        assert after_grid in (
            ViewerEnum.GRID_DISPLAY_NONE.value,
            ViewerEnum.GRID_DISPLAY_DOTS.value,
            ViewerEnum.GRID_DISPLAY_LINES.value,
        )
        assert after_grid != before_grid or before_grid not in (0, 1, 2)

        window.reset_zoom()
        window.select_all_nodes()
        window.layout_graph_down()
    finally:
        window.worker.shutdown()


def test_clone_selection_makes_functional_copy(qapp, tmp_path):
    """克隆当前选中节点：参数一致、面板已绑定、状态为脏（可运行、可导出）。"""
    window = make_window(tmp_path)
    try:
        node = window.graph.create_node("anime_gif.TimeTrimNode")
        assert node.id in window.panels  # 新建节点已绑定
        node.set_property("start", 42.0)
        node.set_property("duration", 7.5)
        node.params = {"start": 42.0, "duration": 7.5}
        node.set_selected(True)

        window.clone_selection()

        clones = [n for n in window.graph.all_nodes() if n is not node]
        assert len(clones) == 1
        clone = clones[0]
        assert clone.id in window.panels, "克隆节点必须绑定面板回调"
        assert clone.params == {"start": 42.0, "duration": 7.5}
        assert clone.panel.values() == {"start": 42.0, "duration": 7.5}
        assert clone.dirty is True
        # 克隆节点被选中并作为说明面板的当前节点。
        assert window._selected_node is clone
        assert window.help.title.text() == "时间截取"
    finally:
        window.worker.shutdown()


def test_library_hover_help_and_create_shows_help(qapp, tmp_path):
    """节点说明：悬停左侧按钮显示对应说明；离开后回退到选中节点/默认文案；
    创建节点后无需点击即可显示说明。"""
    from anime_gif_node_studio.ui import LibraryButton

    window = make_window(tmp_path)
    try:
        buttons = []
        for group in window.node_category_groups.values():
            buttons.extend(group.findChildren(LibraryButton))
        assert buttons, "节点库应有按钮"
        button = buttons[0]

        # 悬停按钮 → 显示对应节点类型说明。
        button.hover_entered.emit(button)
        assert window.help.title.text() == button.definition.title
        assert window.help.category.text() == f"类型：{button.definition.category.value}"
        assert window.help.text.text() == button.help_text

        # 离开按钮（无选中节点）→ 默认文案。
        button.hover_left.emit()
        assert window.help.text.text() == "选择节点以查看用途与操作说明。"

        # 创建节点后无需点击节点即可显示说明。
        node = window.create_node("video_input")
        assert window.help.title.text() == "视频输入"
        assert window.help.text.text() == node.help

        # 悬停按钮优先于选中节点；离开后回退到选中节点说明。
        button.hover_entered.emit(button)
        assert window.help.title.text() == button.definition.title
        button.hover_left.emit()
        assert window.help.title.text() == "视频输入"
        assert window.help.text.text() == node.help
    finally:
        window.worker.shutdown()


def test_spinboxes_have_keyboard_tracking_disabled(qapp):
    """所有数值输入框（SliderSpinBox 内部、纯数值框）关闭键盘逐键跟踪：
    键盘编辑只在提交（Enter/焦点离开）时发值 —— 自动模式不会在用户键入
    一半时触发运行，提交后立即正常触发。"""
    from anime_gif_node_studio.node_base import (
        NodeCategory,
        NodeDefinition,
        ParameterPanel,
        ParamDefinition as P,
        SliderSpinBox,
    )

    slider = SliderSpinBox(0, 100, 10.0)
    assert slider.spin.keyboardTracking() is False

    definition = NodeDefinition(
        "time_trim", "时间截取", NodeCategory.PREFORMAT,
        params=(P("duration", "持续秒数", "float", 5.0, 0.1, 3600, widget="spin"),),
    )
    panel = ParameterPanel(definition)
    spin = panel.widgets["duration"]
    assert isinstance(spin, QtWidgets.QAbstractSpinBox)
    assert spin.keyboardTracking() is False


def test_spinbox_typing_emits_changed_only_on_commit(qapp):
    """键盘输入期间不逐键触发 changed；焦点离开（提交）后才触发一次。
    （自动模式据此只在没有正在被编辑的数值输入组件时才运行。）"""
    from anime_gif_node_studio.node_base import (
        NodeCategory,
        NodeDefinition,
        ParameterPanel,
        ParamDefinition as P,
    )

    definition = NodeDefinition(
        "time_trim", "时间截取", NodeCategory.PREFORMAT,
        params=(P("start", "开始 %", "float", 0.0, 0, 100),),
    )
    panel = ParameterPanel(definition)
    other = QtWidgets.QPushButton("other")
    panel.layout().addRow(other)
    panel.show()
    qapp.processEvents()
    emitted = []
    panel.changed.connect(lambda values: emitted.append(dict(values)))
    spin = panel.widgets["start"].spin
    spin.setFocus()
    qapp.processEvents()
    # 键入（编辑中）：line edit 文本逐字符变化，但值未提交、不发 changed。
    line_edit = spin.lineEdit()
    line_edit.setText("4")
    line_edit.setText("42")
    line_edit.setText("42.5")
    qapp.processEvents()
    assert emitted == [], f"键入过程中不应触发 changed：{emitted}"
    assert spin.value() == 0.0
    # 提交（焦点离开/Enter）：只触发一次，值为提交值。
    other.setFocus()
    qapp.processEvents()
    assert len(emitted) == 1, emitted
    assert emitted[0]["start"] == 42.5
    panel.close()
