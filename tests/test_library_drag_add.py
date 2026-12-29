"""节点库拖动添加（ADR-0176）：LibraryButton 起拖 → StudioViewer 接放 → MainWindow 中心落位。

覆盖：
- 拖拽源：左键移动越过 QApplication.startDragDistance() 才起拖，MIME 负载 = 节点 kind；
  起拖后释放不再触发 clicked；未越阈值的单击仍触发 clicked 并建节点；
- 画布接收：自定义 MIME 被 dragEnter / dragMove 接受，库自带格式（text/plain 等）与
  未知格式按库原行为；未知格式 drop 不建节点；
- 创建：节点中心落在落点（mapToScene，无抖动）、面板绑定、帮助刷新、单条撤销；
- 背景框：拖动 = 默认尺寸、中心落点、不看选中节点；运行中拒绝创建（普通节点不受影响）。

QApplication 必须先于任何节点定义实例化（offscreen）。QDrag.exec 的平台循环离屏跑不了，
拖拽源用桩替换 ``LibraryButton._exec_drag``。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui, QtWidgets

pytestmark = pytest.mark.decision("176")


@pytest.fixture(scope="module")
def qt_app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(scope="module")
def settings():
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = Path(tempfile.mkdtemp(prefix="agif_drag_add_"))
    return SettingsManager(str(tmp / "settings.ini"))


@pytest.fixture(scope="module")
def window(qt_app, settings):
    from gif_node_studio.ui import ui as ui_module

    tmp = Path(tempfile.mkdtemp(prefix="agif_drag_add_win_"))
    win = ui_module.MainWindow(workspace=str(tmp / "cache"), settings=settings)
    yield win
    win.worker.shutdown()
    win.close()


@pytest.fixture(autouse=True)
def _clean_window(window):
    yield
    from gif_node_studio.nodes.node_base import StudioNode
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


def _button_by_kind(window, kind: str):
    for buttons in window.node_category_buttons.values():
        for button in buttons:
            if button.definition.kind == kind:
                return button
    raise AssertionError(f"节点库缺少 kind={kind} 的按钮")


def _kind_mime(kind: str) -> QtCore.QMimeData:
    from gif_node_studio.ui.widgets import NODE_KIND_MIME

    mime = QtCore.QMimeData()
    mime.setData(NODE_KIND_MIME, QtCore.QByteArray(kind.encode("utf-8")))
    return mime


def _send_mouse(widget, event_type, pos: QtCore.QPoint, button, buttons) -> None:
    event = QtGui.QMouseEvent(
        event_type,
        QtCore.QPointF(pos),
        QtCore.QPointF(widget.mapToGlobal(pos)),
        button,
        buttons,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    QtWidgets.QApplication.sendEvent(widget, event)


def _drop_event(pos: QtCore.QPoint, mime: QtCore.QMimeData) -> QtGui.QDropEvent:
    return QtGui.QDropEvent(
        QtCore.QPointF(pos),
        QtCore.Qt.DropAction.CopyAction,
        mime,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )


def test_library_button_drag_carries_kind_and_suppresses_click(window, monkeypatch):
    from gif_node_studio.ui.widgets import NODE_KIND_MIME, LibraryButton

    kind = "blank_sequence"
    button = _button_by_kind(window, kind)
    # 离屏下窗口从未 show：布局未激活，按钮实际尺寸塌成 100×3，QAbstractButton.hitButton()
    # 永远命中失败 → 给一个可用几何（事件同步发送，布局不会中途覆盖）。
    button.resize(200, 30)
    recorded: list[tuple[bool, str]] = []

    def fake_exec(button_self, drag):
        mime = drag.mimeData()
        recorded.append(
            (mime.hasFormat(NODE_KIND_MIME), bytes(mime.data(NODE_KIND_MIME)).decode("utf-8"))
        )

    monkeypatch.setattr(LibraryButton, "_exec_drag", fake_exec)
    clicks: list[int] = []
    button.clicked.connect(lambda *_: clicks.append(1))

    distance = QtWidgets.QApplication.startDragDistance()
    left = QtCore.Qt.MouseButton.LeftButton
    no_button = QtCore.Qt.MouseButton.NoButton

    _send_mouse(button, QtCore.QEvent.Type.MouseButtonPress, QtCore.QPoint(5, 5), left, left)
    # 阈值内移动：不起拖
    _send_mouse(
        button,
        QtCore.QEvent.Type.MouseMove,
        QtCore.QPoint(5 + max(distance - 1, 0), 5),
        no_button,
        left,
    )
    assert recorded == []
    # 越过阈值：起拖，负载 = kind
    _send_mouse(
        button,
        QtCore.QEvent.Type.MouseMove,
        QtCore.QPoint(5 + distance + 5, 5),
        no_button,
        left,
    )
    assert recorded == [(True, kind)]
    assert clicks == []
    # 起拖后的释放事件被吞掉：不触发 clicked
    _send_mouse(button, QtCore.QEvent.Type.MouseButtonRelease, QtCore.QPoint(40, 5), left, no_button)
    assert clicks == []
    assert button.isDown() is False
    # 之后的普通单击仍触发 clicked 一次（bool checked）
    _send_mouse(button, QtCore.QEvent.Type.MouseButtonPress, QtCore.QPoint(5, 5), left, left)
    _send_mouse(button, QtCore.QEvent.Type.MouseButtonRelease, QtCore.QPoint(5, 5), left, no_button)
    assert len(clicks) == 1


def test_library_button_click_without_drag_still_creates_centered_node(window, monkeypatch):
    from gif_node_studio.ui.widgets import LibraryButton

    def fail_exec(button_self, drag):
        raise AssertionError("未越过拖动阈值不应起拖")

    monkeypatch.setattr(LibraryButton, "_exec_drag", fail_exec)
    button = _button_by_kind(window, "blank_sequence")
    button.resize(200, 30)  # 离屏未 show 的窗口布局未激活，见上一条用例注释
    left = QtCore.Qt.MouseButton.LeftButton
    no_button = QtCore.Qt.MouseButton.NoButton

    _send_mouse(button, QtCore.QEvent.Type.MouseButtonPress, QtCore.QPoint(5, 5), left, left)
    _send_mouse(button, QtCore.QEvent.Type.MouseButtonRelease, QtCore.QPoint(5, 5), left, no_button)

    nodes = [n for n in window.graph.all_nodes()]
    assert len(nodes) == 1
    # 点击路径仍是视口中心 ±10% 抖动：节点中心落在视口中心附近
    viewer = window.graph.viewer()
    center = viewer.mapToScene(viewer.viewport().rect().center())
    bounds = nodes[0].view.boundingRect()
    node_center_x = nodes[0].x_pos() + bounds.width() / 2
    node_center_y = nodes[0].y_pos() + bounds.height() / 2
    assert abs(node_center_x - center.x()) <= 0.11 * bounds.width() + 1e-6
    assert abs(node_center_y - center.y()) <= 0.11 * bounds.height() + 1e-6


def test_viewer_accepts_node_kind_mime_and_keeps_stock_formats(window):
    viewer = window.graph.viewer()
    left = QtCore.Qt.MouseButton.LeftButton
    none_mod = QtCore.Qt.KeyboardModifier.NoModifier
    copy = QtCore.Qt.DropAction.CopyAction

    # QDragEnterEvent / QDropEvent 不持有 QMimeData（只存指针）：mime 必须落到局部变量，
    # 否则临时的 QMimeData 被回收后 hasFormat() 读到悬空指针直接崩。
    kind_mime = _kind_mime("blank_sequence")
    enter = QtGui.QDragEnterEvent(QtCore.QPoint(10, 10), copy, kind_mime, left, none_mod)
    viewer.dragEnterEvent(enter)
    assert enter.isAccepted()

    move = QtGui.QDragMoveEvent(QtCore.QPoint(10, 10), copy, kind_mime, left, none_mod)
    viewer.dragMoveEvent(move)
    assert move.isAccepted()

    # 库自带格式仍按库行为接受（回落 super()）
    plain = QtCore.QMimeData()
    plain.setText("hello")
    plain_enter = QtGui.QDragEnterEvent(QtCore.QPoint(10, 10), copy, plain, left, none_mod)
    viewer.dragEnterEvent(plain_enter)
    assert plain_enter.isAccepted()

    # 未知格式仍被拒绝（库 ignore）
    other = QtCore.QMimeData()
    other.setData("application/x-not-ours", b"x")
    other_enter = QtGui.QDragEnterEvent(QtCore.QPoint(10, 10), copy, other, left, none_mod)
    viewer.dragEnterEvent(other_enter)
    assert not other_enter.isAccepted()


def test_drop_creates_node_centered_on_scene_point(window):
    from gif_node_studio.nodes.node_base import StudioNode

    viewer = window.graph.viewer()
    before = {n.id for n in window.graph.all_nodes()}
    stack = window.graph.undo_stack()
    before_count = stack.count()

    view_point = QtCore.QPoint(140, 110)
    scene_point = viewer.mapToScene(view_point)
    mime = _kind_mime("blank_sequence")
    viewer.dropEvent(_drop_event(view_point, mime))

    new_nodes = [n for n in window.graph.all_nodes() if n.id not in before]
    assert len(new_nodes) == 1
    node = new_nodes[0]
    assert isinstance(node, StudioNode)
    bounds = node.view.boundingRect()
    assert node.x_pos() + bounds.width() / 2 == pytest.approx(scene_point.x(), abs=1e-6)
    assert node.y_pos() + bounds.height() / 2 == pytest.approx(scene_point.y(), abs=1e-6)
    # 不是左上角落点（旧的库原生拖放通道会是左上角）
    assert node.x_pos() != pytest.approx(scene_point.x(), abs=1e-6)
    # 应用侧绑定与帮助刷新走同一条创建漏斗
    assert node.id in window.panels
    assert window._selected_node is node
    # 整次创建 = 一条撤销
    assert stack.count() - before_count == 1
    stack.undo()
    assert node.id not in {n.id for n in window.graph.all_nodes()}


def test_drop_backdrop_is_default_size_centered_and_ignores_selection(window):
    from gif_node_studio.nodes.backdrop import EditableBackdropNode
    from gif_node_studio.nodes.node_base import StudioNode

    viewer = window.graph.viewer()
    # 参照：直接建一个背景框读默认尺寸，随后撤销掉
    reference = window.graph.create_node(EditableBackdropNode.type_, name="参考框")
    default_size = reference.view.boundingRect().size()
    window.graph.undo_stack().undo()
    assert reference.id not in {n.id for n in window.graph.all_nodes()}

    # 选中一个远离落点的节点：若套「包裹选中」会得到巨大且偏离落点的框
    selected = window.create_node_at("blank_sequence", QtCore.QPointF(2000.0, 2000.0))
    selected.view.setSelected(True)
    assert window.graph.selected_nodes()

    view_point = QtCore.QPoint(160, 120)
    scene_point = viewer.mapToScene(view_point)
    mime = _kind_mime("backdrop")
    viewer.dropEvent(_drop_event(view_point, mime))

    backdrops = [n for n in window.graph.all_nodes() if not isinstance(n, StudioNode)]
    assert len(backdrops) == 1
    box = backdrops[0]
    bounds = box.view.boundingRect()
    assert bounds.width() == pytest.approx(default_size.width())
    assert bounds.height() == pytest.approx(default_size.height())
    assert box.x_pos() + bounds.width() / 2 == pytest.approx(scene_point.x(), abs=1e-6)
    assert box.y_pos() + bounds.height() / 2 == pytest.approx(scene_point.y(), abs=1e-6)
    # 没套选中节点的包裹范围
    assert box.x_pos() + bounds.width() < selected.x_pos()


def test_drop_with_unknown_mime_creates_nothing(window):
    viewer = window.graph.viewer()
    other = QtCore.QMimeData()
    other.setData("application/x-not-ours", b"\x01")
    viewer.dropEvent(_drop_event(QtCore.QPoint(120, 90), other))
    assert window.graph.all_nodes() == []


def test_drop_backdrop_rejected_while_worker_busy_but_node_still_allowed(window, monkeypatch):
    viewer = window.graph.viewer()
    monkeypatch.setattr(type(window.worker), "busy", property(lambda self: True))

    backdrop_mime = _kind_mime("backdrop")
    viewer.dropEvent(_drop_event(QtCore.QPoint(120, 90), backdrop_mime))
    assert window.graph.all_nodes() == []

    node_mime = _kind_mime("blank_sequence")
    viewer.dropEvent(_drop_event(QtCore.QPoint(120, 90), node_mime))
    assert len([n for n in window.graph.all_nodes()]) == 1
