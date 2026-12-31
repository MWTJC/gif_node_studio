"""反向拖回原输出端口后管线掉色回归测试（ADR-0195）。

背景：管线色 = 输出端口色（ADR-0118 方案 C）只在两条路径上色——手动连线
（``port_connected`` 信号 → ``theme._on_port_connected``）与反序列化/克隆后
``recolor_all_pipes``。库的 ``apply_live_connection`` 在「按住已连接的输入端口、
拖回它原来的输出端口」时走 restore 分支（``_detached_port == end_port`` 或位移
≤ 2px）：删除旧 PipeItem 后直接 ``establish_connection`` 新建管线，**不发
port_connected 信号** → 新管线保持库默认橙色（PipeEnum.COLOR）。重复操作每次都会
重新出现，表现为「鼠标重复从 b 输入口连到 a 输出口，连线颜色会变化」。

修复：``StudioViewer.establish_connection`` 建完管线后按输出端口色着色（所有管线
都经此方法创建，restore 分支与正常建线共用）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore
from NodeGraphQt.constants import PipeEnum
from NodeGraphQt.qgraphics.pipe import PipeItem

pytestmark = pytest.mark.decision("195")

DEFAULT_ORANGE = tuple(PipeEnum.COLOR.value)


class _ReleaseEventStub:
    """apply_live_connection 只读 event.scenePos()。"""

    def __init__(self, scene_pos):
        self._scene_pos = scene_pos

    def scenePos(self):
        return self._scene_pos


def _real_pipes(graph) -> list[PipeItem]:
    return [
        item
        for item in graph.scene().items()
        if isinstance(item, PipeItem) and item.output_port is not None
    ]


def _port_center(port_view) -> QtCore.QPointF:
    return port_view.mapToScene(port_view.boundingRect().center())


def _reverse_drag_back(window, input_port, output_port) -> None:
    """模拟：在已连接的输入端口按下 → 拖回原输出端口松手（restore 分支）。"""
    viewer = window.graph.viewer()
    old_pipe = input_port.view.connected_pipes[0]
    viewer._start_port = input_port.view
    viewer._detached_port = output_port.view
    viewer._origin_pos = QtCore.QPoint(50, 50)
    viewer._previous_pos = QtCore.QPoint(50, 50)
    viewer._LIVE_PIPE.setVisible(True)
    old_pipe.delete()
    viewer.apply_live_connection(_ReleaseEventStub(_port_center(output_port.view)))


def test_reverse_drag_to_same_output_keeps_pipe_color(make_window):
    window = make_window()
    graph = window.graph
    source = graph.create_node("anime_gif.BrightnessNode")
    target = graph.create_node("anime_gif.InvertNode")
    out_port = source.output_ports()[0]
    in_port = target.input_ports()[0]
    out_port.connect_to(in_port)

    pipes = _real_pipes(graph)
    assert len(pipes) == 1
    assert tuple(pipes[0].color) == tuple(out_port.color)

    for round_index in range(2):
        _reverse_drag_back(window, in_port, out_port)
        pipes = _real_pipes(graph)
        assert len(pipes) == 1, f"第 {round_index + 1} 次反向拖拽后应只有 1 条实线"
        assert tuple(pipes[0].color) == tuple(out_port.color), (
            f"第 {round_index + 1} 次反向拖回原输出端口后管线掉色："
            f"{tuple(pipes[0].color)} != 输出端口色 {tuple(out_port.color)}"
        )
        assert tuple(pipes[0].color) != DEFAULT_ORANGE
        # 模型连线仍然存在（restore 分支不删模型连接）
        assert out_port in in_port.connected_ports()


def test_normal_connect_via_viewer_stays_colored(make_window):
    """正常建线（PortItem.connect_to → establish_connection）同样按输出端口色着色。"""
    window = make_window()
    graph = window.graph
    source = graph.create_node("anime_gif.SequenceCropNode")
    target = graph.create_node("anime_gif.SequenceOverlayNode")
    out_port = source.output_ports()[0]
    in_port = target.input_ports()[0]
    # 走 view 级 connect_to（与拖拽建线同一路径，不走模型 Port.connect_to 的信号）
    out_port.view.connect_to(in_port.view)
    pipes = _real_pipes(graph)
    assert len(pipes) == 1
    assert tuple(pipes[0].color) == tuple(out_port.color)
