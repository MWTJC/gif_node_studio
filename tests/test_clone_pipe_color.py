"""克隆节点后连线色回退回归测试（ADR-0119，补全 ADR-0118 例外）。

背景：方案 C（ADR-0118）让管线色跟随输出端口色，但只覆盖了两条路径——
手动连线（port_connected 信号）与 deserialize（recolor_all_pipes 兜底）。
克隆走 graph.copy_nodes + paste_nodes，paste 内部经 _deserialize 建连，
同样不触发 port_connected，而 _clone_nodes 之前没有事后重刷——克隆产生的
新管线保持库默认橙色（PipeEnum.COLOR (175,95,30)），手动重连后才恢复。

本测试：搭 VideoInput → Format → Brightness 链，克隆三个节点后断言
全部实线管线 = 输出端口色、无橙色回退。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets
from NodeGraphQt.constants import PipeEnum
from NodeGraphQt.qgraphics.pipe import PipeItem

DEFAULT_ORANGE = tuple(PipeEnum.COLOR.value)

pytestmark = pytest.mark.decision("119")


def _ensure_app() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _real_pipes(graph) -> list[PipeItem]:
    """场景里两端都接上的实线管线（排除拖拽幽灵管线：output_port 为 None）。"""
    return [
        item
        for item in graph.scene().items()
        if isinstance(item, PipeItem) and item.output_port is not None
    ]


def _build_window():
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = Path(tempfile.mkdtemp(prefix="agif_clone_"))
    return ui_module.MainWindow(
        workspace=str(tmp / "cache"),
        settings=SettingsManager(str(tmp / "settings.ini")),
    )


def test_clone_keeps_pipe_colors():
    """克隆带连线的节点后，新管线色 = 输出端口色，不回退库默认橙色。"""
    _ensure_app()
    window = _build_window()
    try:
        graph = window.graph
        video = graph.create_node("anime_gif.VideoInputNode")
        fmt = graph.create_node("anime_gif.FormatNode")
        bright = graph.create_node("anime_gif.BrightnessNode")

        # 手动连线：走 port_connected → 管线色 = 输出端口色（ADR-0118 路径 1）。
        video.output_ports()[0].connect_to(fmt.input_ports()[0])
        fmt.output_ports()[0].connect_to(bright.input_ports()[0])

        before = _real_pipes(graph)
        assert len(before) == 2, f"初始应有 2 条实线，实得 {len(before)}"
        for pipe in before:
            assert tuple(pipe.color) == tuple(pipe.output_port.color), (
                f"初始管线应已着色：{tuple(pipe.color)} != {tuple(pipe.output_port.color)}"
            )

        # 克隆整条链（ADR-0119：paste 走 _deserialize 建连，不触发
        # port_connected，需重刷管线色）。
        clones = window._clone_nodes([video, fmt, bright])
        assert len(clones) == 3

        after = _real_pipes(graph)
        assert len(after) == 4, f"克隆后应有 4 条实线（原 2 + 克隆 2），实得 {len(after)}"
        for pipe in after:
            assert tuple(pipe.color) == tuple(pipe.output_port.color), (
                f"管线色回退：{tuple(pipe.color)} != 输出端口色 {tuple(pipe.output_port.color)}"
            )
            assert tuple(pipe.color) != DEFAULT_ORANGE, "克隆后不应残留库默认橙色"
    finally:
        window.worker.shutdown()
