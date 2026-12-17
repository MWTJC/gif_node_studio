"""非法连接在建线前拦截（ADR-0161）回归测试。

覆盖：
- StudioViewer 校验：类型不符的端口对 ``_validate_accept_connection`` 返回 False
  （悬停时库把指针画成紫色）；
- 松手拦截：不建新线、不断开原有合法连接、不向撤销栈新增命令、收起 live pipe，
  并发出 ``connection_rejected`` 原因（含源/目标节点名与端口类型）；
- 合法连接经同一路径正常建立并入撤销栈；
- 提示文案：节点名 + 端口名 + 端口类型标签；
- 存档清洗：``sanitize_session_data`` 剔除端口类型不符的连线并写入读取报告。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtGui, QtWidgets

from NodeGraphQt import NodeGraph
from NodeGraphQt.qgraphics.pipe import PipeItem

from gif_node_studio.nodes.backdrop import EditableBackdropNode
from gif_node_studio.nodes.registry import NODE_CLASSES
from gif_node_studio.ui import studio_viewer

pytestmark = pytest.mark.decision("161")


@pytest.fixture(scope="module")
def qt_app():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


@pytest.fixture()
def studio_graph(qt_app):
    """带 StudioViewer 的画布：graph / viewer / undo_stack（与 MainWindow 同构）。"""
    stack = QtGui.QUndoStack()
    viewer = studio_viewer.StudioViewer(undo_stack=stack)
    graph = NodeGraph(undo_stack=stack, viewer=viewer)
    factory = graph.node_factory
    factory.clear_registered_nodes()
    graph.register_node(EditableBackdropNode, alias="Backdrop")
    graph.register_nodes(NODE_CLASSES)
    return graph, viewer, stack


class _DropEvent:
    """最小松手事件：apply_live_connection 只读 scenePos()。"""

    def __init__(self, scene_pos):
        self._scene_pos = scene_pos

    def scenePos(self):
        return self._scene_pos


def _port_center(port_item):
    return port_item.mapToScene(port_item.boundingRect().center())


def _pipe_count(graph) -> int:
    return sum(1 for item in graph.scene().items() if isinstance(item, PipeItem))


def _begin_drag(viewer, start_port_item):
    """进入「正在拖拽连线」状态（等价于库在端口按下鼠标后的内部状态）。"""
    viewer._start_port = start_port_item
    viewer._LIVE_PIPE.setVisible(True)


def test_viewer_rejects_illegal_drop_and_keeps_existing_connection(studio_graph):
    graph, viewer, stack = studio_graph
    blank = graph.create_node("anime_gif.BlankSequenceNode", name="空白序列", pos=[0, 0])
    video = graph.create_node("anime_gif.VideoInputNode", name="视频输入", pos=[0, 400])
    gray = graph.create_node("anime_gif.GrayscaleNode", name="灰度化", pos=[500, 0])

    out_blank = blank.outputs()["序列图片"]
    out_video = video.outputs()["格式化清单"]
    in_gray = gray.inputs()["序列图片"]
    out_blank.connect_to(in_gray)  # 原有合法连接（清单 → 序列图片 的旧合法线）

    # 悬停校验：合法/非法（两个方向都要认）
    assert viewer._validate_accept_connection(out_blank.view, in_gray.view) is True
    assert viewer._validate_accept_connection(out_video.view, in_gray.view) is False
    assert viewer._validate_accept_connection(in_gray.view, out_video.view) is False

    reasons: list[str] = []
    viewer.connection_rejected.connect(reasons.append)
    before_stack = (stack.count(), stack.index())
    before_pipes = _pipe_count(graph)

    _begin_drag(viewer, out_video.view)
    viewer.apply_live_connection(_DropEvent(_port_center(in_gray.view)))

    assert reasons == ["非法连接：视频输入.格式化清单（格式化清单） → 灰度化.序列图片（序列图片）"]
    assert [port.name() for port in in_gray.connected_ports()] == ["序列图片"], "原有合法连接被断开"
    assert (stack.count(), stack.index()) == before_stack, "拦截不应向撤销栈写入任何命令"
    assert viewer._LIVE_PIPE.isVisible() is False, "live pipe 应收起"
    assert _pipe_count(graph) == before_pipes, "不应新建管线"


def test_viewer_allows_legal_drop_into_undo_stack(studio_graph):
    graph, viewer, stack = studio_graph
    blank1 = graph.create_node("anime_gif.BlankSequenceNode", name="空白序列1", pos=[0, 0])
    blank2 = graph.create_node("anime_gif.BlankSequenceNode", name="空白序列2", pos=[0, 300])
    gray = graph.create_node("anime_gif.GrayscaleNode", name="灰度化", pos=[500, 0])

    out_blank = blank1.outputs()["序列图片"]
    in_gray = gray.inputs()["序列图片"]
    stack.clear()
    reasons: list[str] = []
    viewer.connection_rejected.connect(reasons.append)

    _begin_drag(viewer, out_blank.view)
    viewer.apply_live_connection(_DropEvent(_port_center(in_gray.view)))

    assert reasons == []
    assert [port.node().name() for port in in_gray.connected_ports()] == ["空白序列1"]
    assert stack.count() == 1 and stack.index() == 1, "合法连线应进入撤销栈（单条宏）"
    assert viewer._LIVE_PIPE.isVisible() is False
    # 第二个空白序列未连接，保持独立
    assert blank2.outputs()["序列图片"].connected_ports() == []


def test_connection_message_names_nodes_and_port_types(studio_graph):
    graph, _viewer, _stack = studio_graph
    from gif_node_studio.ui.ui import _connection_type_mismatch

    video = graph.create_node("anime_gif.VideoInputNode", name="视频输入")
    gray = graph.create_node("anime_gif.GrayscaleNode", name="灰度化")

    in_port = gray.inputs()["序列图片"]
    out_port = video.outputs()["格式化清单"]
    message = _connection_type_mismatch(in_port, out_port)
    assert message == "非法连接：视频输入.格式化清单（格式化清单） → 灰度化.序列图片（序列图片）"
    # 类型一致 → 无原因
    legal = gray.inputs()["序列图片"]
    assert _connection_type_mismatch(legal, gray.outputs()["序列图片"]) is None


def test_sanitize_drops_illegal_connections_and_reports(studio_graph):
    graph, _viewer, _stack = studio_graph
    from gif_node_studio.ui.session import sanitize_session_data

    data = {
        "nodes": {
            "gray": {"type_": "anime_gif.GrayscaleNode", "name": "灰度化", "custom": {}},
            "video": {"type_": "anime_gif.VideoInputNode", "name": "视频输入", "custom": {}},
            "blank": {"type_": "anime_gif.BlankSequenceNode", "name": "空白序列", "custom": {}},
            "gray2": {"type_": "anime_gif.GrayscaleNode", "name": "灰度化2", "custom": {}},
        },
        "connections": [
            {"in": ["gray", "序列图片"], "out": ["video", "格式化清单"]},  # 非法：清单→序列
            {"in": ["gray2", "序列图片"], "out": ["blank", "序列图片"]},  # 合法
        ],
    }
    report = sanitize_session_data(data, graph.node_factory)

    assert data["connections"] == [{"in": ["gray2", "序列图片"], "out": ["blank", "序列图片"]}]
    assert report.illegal_connections == [
        "非法连接：视频输入.格式化清单（格式化清单） → 灰度化.序列图片（序列图片）"
    ]
    assert report.has_adjustments()
