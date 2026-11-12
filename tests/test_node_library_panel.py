"""节点库按钮的**覆盖契约**：每个可放置节点在库里都有按钮。

按钮的视觉形态（单列列表、整行 QPushButton、图标来源与尺寸）属于 UI 设计细节，沉淀在
`docs/node-authoring-guide.md` 与 ADR-0111，不在此断言（ADR-0149：外观验收退出测试）。
这里只守一类真实回归：**新增节点忘了给库里加入口**（用户点不到它）。

QApplication 必须先于任何节点定义实例化（offscreen）。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets

pytestmark = pytest.mark.decision("111")


def _ensure_app() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _build_mainwindow():
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = Path(tempfile.mkdtemp(prefix="agif_lib_"))
    return ui_module.MainWindow(
        workspace=str(tmp / "cache"),
        settings=SettingsManager(str(tmp / "settings.ini")),
    )


def _library_buttons(window):
    for box in window.node_category_groups.values():
        layout = box.layout()
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if widget is not None:
                yield widget


def test_every_node_has_a_library_button():
    """库按钮数 = NODE_CLASSES(+背景框)；每个节点 kind 都有入口，且按钮可识别（标题非空）。"""
    _ensure_app()
    from gif_node_studio.nodes.registry import node_definitions

    expected = {definition.kind for definition in node_definitions()}
    window = _build_mainwindow()
    try:
        buttons = list(_library_buttons(window))
        assert len(buttons) == len(expected) + 1, (
            f"库按钮数 {len(buttons)} != 节点定义数 {len(expected)} + 背景框"
        )
        kinds = {
            button.definition.kind
            for button in buttons
            if getattr(button, "definition", None) is not None
        }
        missing = expected - kinds
        assert not missing, f"这些节点在节点库里没有按钮：{sorted(missing)}"
        assert all(button.text() for button in buttons), "按钮标题不应为空（否则无法从库里点选）"
    finally:
        window.worker.shutdown()
        window.close()
