"""Regression tests for: 顶栏撤销/重做、常规快捷键（保存/撤销/重做）、空格键自动模式。

- 顶栏新增「撤销」「重做」按钮：绑定常规快捷键（Ctrl+Z / Ctrl+Y 与 Ctrl+Shift+Z），
  可用状态随撤销栈变化（无可撤销/重做时禁用）。
- 「保存」绑定 Ctrl+S（StandardKey.Save）。
- 单次撤销删除刚创建的节点、重做恢复（create_node 的居中定位不入撤销栈）。
- 空格键全局切换「自动」；焦点在数值输入组件时不切换（放行给输入框）。
"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtGui, QtTest, QtWidgets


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


def test_undo_redo_actions_and_conventional_shortcuts(qapp, tmp_path):
    """撤销/重做按钮存在且绑定常规快捷键；保存绑 Ctrl+S；初始无可撤销/重做。"""
    window = make_window(tmp_path)
    try:
        assert window.undo_action.text() == "撤销"
        assert window.redo_action.text() == "重做"
        assert window.undo_action.shortcut() == QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Undo)
        redo_keys = [key.toString() for key in window.redo_action.shortcuts()]
        assert "Ctrl+Y" in redo_keys or "Ctrl+Shift+Z" in redo_keys
        assert window.save_json_action.shortcut() == QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Save)
        # 空撤销栈：两个按钮都不可用。
        assert window.undo_action.isEnabled() is False
        assert window.redo_action.isEnabled() is False
    finally:
        window.worker.shutdown()


def test_undo_removes_created_node_and_redo_restores(qapp, tmp_path):
    """创建节点后：单次撤销删除节点（居中定位不入撤销栈），重做恢复节点。"""
    window = make_window(tmp_path)
    try:
        node = window.create_node("video_input")
        assert window._selected_node is node
        assert window.undo_action.isEnabled() is True
        window.undo()
        assert node.id not in [n.id for n in window.graph.all_nodes()]
        # 撤销创建后选中跟踪被清理（说明面板不引用已移除的节点）。
        assert window._selected_node is None
        assert window.redo_action.isEnabled() is True
        window.redo()
        assert node.id in [n.id for n in window.graph.all_nodes()]
        # 撤销栈清空后按钮回到禁用。
        window.graph.clear_undo_stack()
        assert window.undo_action.isEnabled() is False
        assert window.redo_action.isEnabled() is False
    finally:
        window.worker.shutdown()


def test_space_toggles_auto_mode(qapp, tmp_path):
    """空格键切换「自动」开关。"""
    window = make_window(tmp_path)
    try:
        assert window.auto_action.isChecked() is False
        QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_Space)
        qapp.processEvents()
        assert window.auto_action.isChecked() is True
        QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_Space)
        qapp.processEvents()
        assert window.auto_action.isChecked() is False
    finally:
        window.worker.shutdown()


def test_space_not_toggle_while_editing_spinbox(qapp, tmp_path):
    """数值输入组件获得焦点时，空格交给输入框，不切换自动模式。"""
    from anime_gif_node_studio.node_base import (
        NodeCategory,
        NodeDefinition,
        ParameterPanel,
        ParamDefinition as P,
    )

    window = make_window(tmp_path)
    try:
        definition = NodeDefinition(
            "crop", "画面裁剪", NodeCategory.PREFORMAT,
            params=(P("left", "左 %", "float", 0.0, 0, 99),),
        )
        panel = ParameterPanel(definition)
        panel.show()
        qapp.processEvents()
        spin = panel.widgets["left"].spin
        spin.setFocus()
        qapp.processEvents()
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key.Key_Space)
        qapp.processEvents()
        assert window.auto_action.isChecked() is False
        panel.close()
    finally:
        window.worker.shutdown()
