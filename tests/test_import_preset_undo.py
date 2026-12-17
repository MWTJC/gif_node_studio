"""导入预设的可撤销重放（ADR-0162）回归测试。

覆盖：
- 导入是单个撤销宏「导入预设」（子命令 = create node × N + connect × M，
  不含选中命令 / 面板瞬时写回命令），导入前撤销历史保留；
- 导入后新节点（含背景框）全部选中、旧节点不选中；
- 新节点参数三方一致（模型 / node.params / 面板控件）且为脏；
- 撤销一次回到导入前画布（节点/位置/连线），重做一次内容复原
  （参数/连线/面板绑定/管线色）。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets

from gif_node_studio.nodes.node_base import StudioNode

pytestmark = pytest.mark.decision("162")

PRESET = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "gif_node_studio"
    / "node_presets"
    / "序列GIF化.json"
)


@pytest.fixture(scope="module")
def qt_app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def settings():
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = Path(tempfile.mkdtemp(prefix="agif_import_undo_"))
    return SettingsManager(str(tmp / "settings.ini"))


@pytest.fixture(scope="module")
def window(qt_app, settings):
    from gif_node_studio.ui import ui as ui_module

    tmp = Path(tempfile.mkdtemp(prefix="agif_import_undo_win_"))
    win = ui_module.MainWindow(workspace=str(tmp / "cache"), settings=settings)
    yield win
    win.worker.shutdown()


@pytest.fixture(autouse=True)
def _clean_window(window):
    from gif_node_studio.ui.ui import release_previews

    nodes = [node for node in window.graph.all_nodes() if isinstance(node, StudioNode)]
    release_previews(nodes)
    for node in nodes:
        window.backend.for_node(node.id).clear_cache()
        window.panels.pop(node.id, None)
    window.graph.clear_session()
    window.graph.undo_stack().clear()
    window._session_path = None
    window._clean_undo_pos = None
    yield


def _connection_count(graph) -> int:
    return sum(
        len(port.connected_ports())
        for node in graph.all_nodes()
        for port in getattr(node, "input_ports", lambda: [])()
    )


def _studio_nodes(graph) -> list:
    return [node for node in graph.all_nodes() if isinstance(node, StudioNode)]


def test_import_macro_selects_new_nodes_and_syncs_params(window):
    old = window.create_node("blank_sequence")
    stack = window.graph.undo_stack()
    before_ids = {node.id for node in window.graph.all_nodes()}
    assert stack.count() == 1

    window.import_preset_file(PRESET)

    assert (stack.count(), stack.index()) == (2, 2), "导入应只新增 1 条撤销命令"
    macro = stack.command(1)
    assert macro.text() == "导入预设"
    children = [macro.child(i).text() for i in range(macro.childCount())]
    assert not [text for text in children if "selected" in text], "导入宏不应混入选中命令"
    assert not [text for text in children if text.startswith("property")], "导入宏不应混入面板瞬时写回命令"
    assert len([text for text in children if text.startswith("create node:")]) == 6  # 5 节点 + 1 背景框
    assert len([text for text in children if text.startswith("connect")]) == 4
    assert stack.command(0).text().startswith("create node:"), "导入前的撤销历史应保留"

    new_nodes = [node for node in window.graph.all_nodes() if node.id not in before_ids]
    assert len(new_nodes) == 6
    selected_ids = {node.id for node in window.graph.selected_nodes()}
    assert selected_ids == {node.id for node in new_nodes}, "导入的新节点（含背景框）应全部选中"
    assert old.id not in selected_ids

    studio = [node for node in new_nodes if isinstance(node, StudioNode)]
    gif_export = next(node for node in studio if node.name() == "GIF 合成")
    assert gif_export.params["fps"] == 30.0  # 预设值（默认 12）
    assert gif_export.get_property("fps") == 30.0
    assert gif_export.panel.values()["fps"] == 30.0
    assert all(node.dirty for node in studio)
    assert all(node.id in window.panels for node in studio)
    assert _connection_count(window.graph) == 4


def test_import_undo_restores_previous_canvas_and_redo_restores_import(window):
    from NodeGraphQt.qgraphics.pipe import PipeItem

    old = window.create_node("blank_sequence")
    old_before = (old.x_pos(), old.y_pos(), dict(old.params))
    stack = window.graph.undo_stack()
    before_ids = {node.id for node in window.graph.all_nodes()}

    window.import_preset_file(PRESET)
    after_ids = {node.id for node in window.graph.all_nodes()}
    assert len(after_ids) == 7
    assert window._session_dirty is True

    window.undo()
    assert {node.id for node in window.graph.all_nodes()} == before_ids
    assert (old.x_pos(), old.y_pos(), dict(old.params)) == old_before
    assert _connection_count(window.graph) == 0, "撤销应移除导入节点及其连线"
    assert (stack.count(), stack.index()) == (2, 1)

    window.redo()
    assert {node.id for node in window.graph.all_nodes()} == after_ids
    assert _connection_count(window.graph) == 4, "重做应恢复导入连线"
    restored = next(
        node for node in _studio_nodes(window.graph)
        if node.name() == "GIF 合成"
    )
    assert restored.get_property("fps") == 30.0
    assert restored.params["fps"] == 30.0
    assert restored.panel.values()["fps"] == 30.0
    assert restored.dirty is True
    assert all(node.id in window.panels for node in _studio_nodes(window.graph))

    pipes = [
        item for item in window.graph.scene().items()
        if isinstance(item, PipeItem) and item.output_port is not None
    ]
    assert len(pipes) == 4
    assert all(tuple(pipe.color) == tuple(pipe.output_port.color) for pipe in pipes), (
        "重做重建的管线应重刷为输出端口色"
    )
