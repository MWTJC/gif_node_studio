"""背景框（NodeGraphQt BackdropNode）功能回归测试。

- 左侧节点库新增「背景」分组与「背景框」按钮，点击创建 BackdropNode
  （非 StudioNode：不进执行链/面板，右键说明面板悬停显示类型说明）；
- 创建时若已有选中节点：新背景框尺寸覆盖选中节点范围（外扩 40px 边距）；
  无选中节点时在画布中央创建默认尺寸背景框；
- 背景框可重命名：双击（node_double_clicked 信号）弹输入框改名；空名被拒绝；
- 第一次撤销删除刚创建的背景框（初始尺寸/位置不入撤销栈）；
- 删除背景框不影响框内节点；预设保存/读取往返后名称保持。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from NodeGraphQt import BackdropNode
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


def backdrops(window):
    return [node for node in window.graph.all_nodes() if isinstance(node, BackdropNode)]


def test_library_has_backdrop_button(qapp, tmp_path):
    """左侧节点库「背景」分组包含「背景框」按钮，点击后创建 BackdropNode。"""
    from anime_gif_node_studio.node_base import NodeCategory

    window = make_window(tmp_path)
    try:
        box = window.node_category_groups[NodeCategory.BACKDROP]
        buttons = box.findChildren(QtWidgets.QPushButton)
        assert any(button.text() == "背景框" for button in buttons), [b.text() for b in buttons]
        backdrop_button = next(button for button in buttons if button.text() == "背景框")
        backdrop_button.click()
        created = backdrops(window)
        assert len(created) == 1
        assert created[0].name() == "背景框"
        # 非 StudioNode：不进入面板注册表（无参数面板/执行回调）。
        assert created[0].id not in window.panels
    finally:
        window.worker.shutdown()


def test_create_backdrop_wraps_selected_nodes(qapp, tmp_path):
    """创建背景框时若有选中节点，背景框尺寸覆盖选中节点的范围。"""
    window = make_window(tmp_path)
    try:
        n1 = window.create_node("video_input")
        n2 = window.create_node("crop")
        n1.set_pos(100, 100)
        n2.set_pos(500, 300)
        n1.set_selected(True)
        n2.set_selected(True)
        backdrop = window.create_backdrop()
        assert isinstance(backdrop, BackdropNode)
        # 背景框场景矩形必须完全包含两个选中节点的场景矩形（外扩 40px 边距）。
        rect = backdrop.view.sceneBoundingRect()
        assert rect.width() > 300 and rect.height() > 200
        for node in (n1, n2):
            assert rect.contains(node.view.sceneBoundingRect()), node.name()
    finally:
        window.worker.shutdown()


def test_create_backdrop_without_selection_centered(qapp, tmp_path):
    """无选中节点时在画布中央创建默认尺寸背景框。"""
    window = make_window(tmp_path)
    try:
        backdrop = window.create_backdrop()
        assert isinstance(backdrop, BackdropNode)
        width, height = backdrop.size()
        assert width >= 80 and height >= 80
        center = window.graph.viewer().mapToScene(window.graph.viewer().viewport().rect().center())
        backdrop_center = backdrop.view.sceneBoundingRect().center()
        assert abs(backdrop_center.x() - center.x()) < 50
        assert abs(backdrop_center.y() - center.y()) < 50
    finally:
        window.worker.shutdown()


def test_rename_backdrop_via_double_click(qapp, tmp_path, monkeypatch):
    """双击背景框（node_double_clicked 信号）弹框重命名；空名被拒绝。"""
    window = make_window(tmp_path)
    try:
        backdrop = window.create_backdrop()
        assert backdrop.name() == "背景框"

        monkeypatch.setattr(
            QtWidgets.QInputDialog,
            "getText",
            staticmethod(lambda *args, **kwargs: ("关键链路", True)),
        )
        window.graph.node_double_clicked.emit(backdrop)
        assert backdrop.name() == "关键链路"

        # 空白名称被拒绝：名称保持原值。
        monkeypatch.setattr(
            QtWidgets.QInputDialog,
            "getText",
            staticmethod(lambda *args, **kwargs: ("   ", True)),
        )
        window.graph.node_double_clicked.emit(backdrop)
        assert backdrop.name() == "关键链路"

        # 非背景框双击：不做任何事。
        node = window.create_node("video_input")
        window.graph.node_double_clicked.emit(node)
        assert node.name() == "视频输入"
    finally:
        window.worker.shutdown()


def test_rename_backdrop_updates_view_text(qapp, tmp_path):
    """rename_backdrop 改名后标题文本立即更新（view 重绘），可撤销。"""
    window = make_window(tmp_path)
    try:
        backdrop = window.create_backdrop()
        assert window.rename_backdrop(backdrop, " 主流程 ")
        assert backdrop.name() == "主流程"
        assert backdrop.view._properties["name"] == "主流程"
        # 空名 / 未变更返回 False。
        assert not window.rename_backdrop(backdrop, "")
        assert not window.rename_backdrop(backdrop, "主流程")
        # 改名入撤销栈：撤销恢复旧名。
        window.graph.undo_stack().undo()
        assert backdrop.name() == "背景框"
    finally:
        window.worker.shutdown()


def test_first_undo_removes_new_backdrop(qapp, tmp_path):
    """第一次撤销删除刚创建的背景框（初始尺寸/位置视为创建的一部分）。"""
    window = make_window(tmp_path)
    try:
        backdrop = window.create_backdrop()
        assert backdrop in window.graph.all_nodes()
        window.graph.undo_stack().undo()
        assert backdrop not in window.graph.all_nodes()
    finally:
        window.worker.shutdown()


def test_delete_backdrop_keeps_inner_nodes(qapp, tmp_path):
    """删除背景框只移除框本身，框内节点保留。"""
    window = make_window(tmp_path)
    try:
        n1 = window.create_node("video_input")
        n1.set_selected(True)
        backdrop = window.create_backdrop()
        assert backdrop.view.get_nodes(False)  # 框内确实包含 n1
        window.delete_nodes([backdrop])
        assert n1 in window.graph.all_nodes()
        assert backdrop not in window.graph.all_nodes()
    finally:
        window.worker.shutdown()


def test_backdrop_preset_roundtrip(qapp, tmp_path):
    """保存/读取预设后背景框保留，名称不变。"""
    window = make_window(tmp_path)
    try:
        backdrop = window.create_backdrop()
        window.rename_backdrop(backdrop, "关键链路")
        preset = str(tmp_path / "preset.json")
        window.graph.save_session(preset)
        window.graph.clear_session()
        window.graph.load_session(preset)
        loaded = backdrops(window)
        assert len(loaded) == 1
        assert loaded[0].name() == "关键链路"
    finally:
        window.worker.shutdown()
