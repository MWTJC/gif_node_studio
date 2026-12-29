"""画布平移入口回归测试（ADR-0175）。

覆盖：
- 中键拖动在任意位置平移（空白 / 节点体 / 节点外 20 场景像素命中区），
  方向为「内容跟手」，且不移动节点、不改选中、不入撤销栈；
- 中键按在端口上不再误启动拖线（``_start_port`` 保持空、无 live pipe）；
- 空格装填的临时抓手：左键拖动只平移（不选中 / 不拖节点 / 不起橡皮筋）；
  光标 张开手 → 握拳 → 松开还原；松开空格不打断进行中的拖动；
- 应用级过滤器：空格按下装填 / 松开卸下；长按自动重复不翻转；文本输入框 /
  按钮 / 场景标题就地编辑时归焦点控件；窗口失活卸下；空格不再切换「自动」；
- 「自动」改绑 F5。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest

from NodeGraphQt import NodeGraph
from NodeGraphQt.qgraphics.pipe import PipeItem

from gif_node_studio.nodes.backdrop import EditableBackdropNode
from gif_node_studio.nodes.registry import NODE_CLASSES
from gif_node_studio.ui import studio_viewer

pytestmark = pytest.mark.decision("175")


def _pump(app, times=6):
    for _ in range(times):
        app.processEvents()


@pytest.fixture(scope="module")
def qt_app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture()
def studio_graph(qt_app):
    """带 StudioViewer 的画布：graph / viewer / 撤销栈（与 MainWindow 同构）。"""
    stack = QtGui.QUndoStack()
    viewer = studio_viewer.StudioViewer(undo_stack=stack)
    graph = NodeGraph(undo_stack=stack, viewer=viewer)
    factory = graph.node_factory
    factory.clear_registered_nodes()
    graph.register_node(EditableBackdropNode, alias="Backdrop")
    graph.register_nodes(NODE_CLASSES)
    viewer.resize(1200, 800)
    viewer.show()
    _pump(qt_app)
    yield graph, viewer, stack
    viewer.close()


@pytest.fixture(scope="module")
def window(qt_app, tmp_path_factory):
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    tmp = tmp_path_factory.mktemp("canvas_navigation")
    settings = SettingsManager(str(tmp / "settings.ini"))
    win = ui_module.MainWindow(workspace=str(tmp / "cache"), settings=settings)
    win.resize(1400, 900)
    win.show()
    win.activateWindow()
    _pump(qt_app)
    yield win
    # 清空画布 → _session_dirty 变 clean（画布无节点）：本窗口对象若仍被引用，
    # 后续测试里的 QtAsyncio.run(keep_running=False) 关闭遗留窗口时会走 closeEvent，
    # 脏方案会弹「未保存的更改」模态框把无头会话挂死。
    win.graph.clear_session()
    _pump(qt_app)
    win.worker.shutdown()


@pytest.fixture(autouse=True)
def _reset_window_state(window, qt_app):
    """每条用例前复位：卸下装填、关掉自动、焦点交还画布。"""
    window._set_canvas_space_pan(False)
    if window.auto_action.isChecked():
        window.auto_action.setChecked(False)
    window.activateWindow()
    window.graph.viewer().setFocus()
    _pump(qt_app)
    yield
    window._set_canvas_space_pan(False)


# ---------------------------------------------------------------------------
# 画布（StudioViewer）层
# ---------------------------------------------------------------------------


def _view_center(viewer):
    return viewer.mapToScene(viewer.viewport().rect().center())


def _add_node(graph, app, pos=(0, 300)):
    node = graph.create_node("anime_gif.BlankSequenceNode", name="空白序列", pos=list(pos))
    _pump(app)
    return node


def _center_on(viewer, app, point):
    viewer.centerOn(QtCore.QPointF(*point))
    _pump(app)


def _node_rect(viewer, node):
    return viewer.mapFromScene(node.view.sceneBoundingRect()).boundingRect()


def _drag(viewer, app, start, dx, dy, button=QtCore.Qt.MouseButton.MiddleButton):
    before = _view_center(viewer)
    QTest.mousePress(viewer.viewport(), button, QtCore.Qt.KeyboardModifier.NoModifier, start)
    _pump(app, 2)
    for i in (1, 2, 3, 4):
        QTest.mouseMove(
            viewer.viewport(), QtCore.QPoint(start.x() + dx * i // 4, start.y() + dy * i // 4)
        )
        _pump(app, 2)
    QTest.mouseRelease(
        viewer.viewport(),
        button,
        QtCore.Qt.KeyboardModifier.NoModifier,
        QtCore.QPoint(start.x() + dx, start.y() + dy),
    )
    _pump(app, 2)
    after = _view_center(viewer)
    return after.x() - before.x(), after.y() - before.y()


def _assert_panned(view_delta, dx, dy):
    """内容跟手：视图中心在场景里反向移动，量级≈指针位移（按当前缩放 0.5–2 倍）。"""
    assert -2.0 * dx <= view_delta[0] <= -0.5 * dx
    assert -2.0 * dy <= view_delta[1] <= -0.5 * dy


def _assert_not_panned(view_delta):
    assert abs(view_delta[0]) < 0.5 and abs(view_delta[1]) < 0.5


def test_middle_drag_pans_from_empty_canvas(studio_graph, qt_app):
    graph, viewer, stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    before_count = stack.count()
    node_before = (node.view.scenePos().x(), node.view.scenePos().y())
    corner = QtCore.QPoint(viewer.viewport().width() - 30, 30)
    assert viewer.scene().items(viewer.mapToScene(corner)) == []
    delta = _drag(viewer, qt_app, corner, 80, 50)
    _assert_panned(delta, 80, 50)
    assert (node.view.scenePos().x(), node.view.scenePos().y()) == node_before
    assert stack.count() == before_count


def test_middle_drag_pans_from_node_body(studio_graph, qt_app):
    graph, viewer, stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    rect = _node_rect(viewer, node)
    before_selected = list(graph.selected_nodes())
    before_count = stack.count()
    node_before = (node.view.scenePos().x(), node.view.scenePos().y())
    delta = _drag(viewer, qt_app, rect.center(), 80, 50)
    _assert_panned(delta, 80, 50)
    assert (node.view.scenePos().x(), node.view.scenePos().y()) == node_before
    assert list(graph.selected_nodes()) == before_selected
    assert stack.count() == before_count


def test_middle_drag_pans_within_node_hit_halo(studio_graph, qt_app):
    """库的失效区是节点外 20 场景像素内（右侧/下侧）：现在也要能平移。"""
    graph, viewer, _stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    rect = _node_rect(viewer, node)
    start = QtCore.QPoint(rect.right() + 10, rect.center().y())
    delta = _drag(viewer, qt_app, start, 80, 50)
    _assert_panned(delta, 80, 50)


def test_middle_press_on_port_does_not_start_live_connection(studio_graph, qt_app):
    graph, viewer, stack = studio_graph
    node = graph.create_node("anime_gif.GrayscaleNode", name="灰度化", pos=[0, 300])
    _pump(qt_app)
    _center_on(viewer, qt_app, (0, 300))
    port = (list(node.output_ports()) + list(node.input_ports()))[0]
    port_center = viewer.mapFromScene(port.view.sceneBoundingRect().center())
    before_count = stack.count()
    before_pipes = [i for i in viewer.scene().items() if isinstance(i, PipeItem)]

    delta = _drag(viewer, qt_app, port_center, 80, 50)

    _assert_panned(delta, 80, 50)
    assert viewer._start_port is None
    assert not viewer._LIVE_PIPE.isVisible()
    assert stack.count() == before_count
    assert [i for i in viewer.scene().items() if isinstance(i, PipeItem)] == before_pipes


def test_alt_middle_press_stays_on_library_zoom_path(studio_graph, qt_app):
    """Alt+中键仍是库的缩放：本类不拦截（不置 _middle_panning）。"""
    graph, viewer, _stack = studio_graph
    _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    viewer.ALT_state = True
    try:
        QTest.mousePress(
            viewer.viewport(),
            QtCore.Qt.MouseButton.MiddleButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            QtCore.QPoint(600, 400),
        )
        _pump(qt_app, 2)
        assert viewer._middle_panning is False
        QTest.mouseRelease(
            viewer.viewport(),
            QtCore.Qt.MouseButton.MiddleButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
            QtCore.QPoint(600, 400),
        )
        _pump(qt_app, 2)
    finally:
        viewer.ALT_state = False
    assert viewer.MMB_state is False


def test_space_pan_drag_pans_without_selecting_or_moving_node(studio_graph, qt_app):
    graph, viewer, stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    rect = _node_rect(viewer, node)
    node_before = (node.view.scenePos().x(), node.view.scenePos().y())
    before_selected = list(graph.selected_nodes())
    before_count = stack.count()
    viewer.set_space_pan_armed(True)
    delta = _drag(viewer, qt_app, rect.center(), 80, 50, button=QtCore.Qt.MouseButton.LeftButton)
    _assert_panned(delta, 80, 50)
    assert (node.view.scenePos().x(), node.view.scenePos().y()) == node_before
    assert list(graph.selected_nodes()) == before_selected
    assert stack.count() == before_count
    assert viewer._rubber_band.isActive is False


def test_space_pan_cursor_cycle(studio_graph, qt_app):
    graph, viewer, _stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    rect = _node_rect(viewer, node)
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
    viewer.set_space_pan_armed(True)
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.OpenHandCursor
    QTest.mousePress(
        viewer.viewport(),
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
        rect.center(),
    )
    _pump(qt_app, 2)
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.ClosedHandCursor
    QTest.mouseRelease(
        viewer.viewport(),
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
        rect.center(),
    )
    _pump(qt_app, 2)
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.OpenHandCursor
    viewer.set_space_pan_armed(False)
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor


def test_space_release_does_not_interrupt_ongoing_pan_drag(studio_graph, qt_app):
    """拖动中途松开空格：平移继续，直到左键松开才结束。"""
    graph, viewer, _stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    rect = _node_rect(viewer, node)
    viewer.set_space_pan_armed(True)
    start = rect.center()
    before = _view_center(viewer)
    QTest.mousePress(
        viewer.viewport(), QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier, start
    )
    _pump(qt_app, 2)
    QTest.mouseMove(viewer.viewport(), QtCore.QPoint(start.x() + 40, start.y() + 25))
    _pump(qt_app, 2)
    viewer.set_space_pan_armed(False)  # 空格先松开
    QTest.mouseMove(viewer.viewport(), QtCore.QPoint(start.x() + 80, start.y() + 50))
    _pump(qt_app, 2)
    mid = _view_center(viewer)
    assert mid.x() - before.x() < -20.0  # 松空格后仍继续平移
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.ClosedHandCursor
    QTest.mouseRelease(
        viewer.viewport(),
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
        QtCore.QPoint(start.x() + 80, start.y() + 50),
    )
    _pump(qt_app, 2)
    assert viewer._space_panning is False
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor


def test_space_pan_drag_from_empty_canvas_has_no_rubber_band(studio_graph, qt_app):
    graph, viewer, _stack = studio_graph
    _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    viewer.set_space_pan_armed(True)
    corner = QtCore.QPoint(viewer.viewport().width() - 30, 30)
    delta = _drag(viewer, qt_app, corner, 80, 50, button=QtCore.Qt.MouseButton.LeftButton)
    _assert_panned(delta, 80, 50)
    assert viewer._rubber_band.isActive is False
    assert viewer._rubber_band.isVisible() is False


def _send_mouse(viewer, kind, pos, button=QtCore.Qt.MouseButton.LeftButton):
    """直接投递鼠标事件到视口。

    「按-松-迅速再按」的第二次按下 Qt 只发 ``MouseButtonDblClick``（Windows 的
    WM_LBUTTONDBLCLK 不伴随 Press）；这种不经窗口系统的事件之后没有隐式抓取，
    ``QTest.mouseMove`` 会被路由到活动窗口而不是本视图（同进程里存在 MainWindow
    时实测收不到），所以这几步一律 sendEvent。
    """
    buttons = QtCore.Qt.MouseButton.NoButton if kind == QtCore.QEvent.Type.MouseButtonRelease else button
    event = QtGui.QMouseEvent(
        kind,
        QtCore.QPointF(pos),
        QtCore.QPointF(viewer.viewport().mapToGlobal(pos)),
        button,
        buttons,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    QtWidgets.QApplication.sendEvent(viewer.viewport(), event)


def test_space_pan_second_drag_after_quick_repress(studio_graph, qt_app):
    """空格按住不松：拖 → 松 → 迅速再按（只来 DblClick）→ 再拖仍要平移（用户实测缺陷）。"""
    graph, viewer, stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    rect = _node_rect(viewer, node)
    start = rect.center()
    node_before = (node.view.scenePos().x(), node.view.scenePos().y())
    before_count = stack.count()
    viewer.set_space_pan_armed(True)
    mid = QtCore.QPoint(start.x() + 60, start.y() + 30)
    first = _drag(viewer, qt_app, start, 60, 30, button=QtCore.Qt.MouseButton.LeftButton)
    _assert_panned(first, 60, 30)
    # 第二次按下：Windows 的 WM_LBUTTONDBLCLK 不伴随 Press，Qt 只发 MouseButtonDblClick
    before = _view_center(viewer)
    _send_mouse(viewer, QtCore.QEvent.Type.MouseButtonDblClick, mid)
    _pump(qt_app, 2)
    assert viewer._space_panning is True
    target = QtCore.QPoint(mid.x() + 60, mid.y() + 30)
    _send_mouse(viewer, QtCore.QEvent.Type.MouseMove, target)
    _pump(qt_app, 2)
    after = _view_center(viewer)
    _assert_panned((after.x() - before.x(), after.y() - before.y()), 60, 30)
    _send_mouse(viewer, QtCore.QEvent.Type.MouseButtonRelease, target)
    _pump(qt_app, 2)
    assert viewer._space_panning is False
    assert viewer.viewport().cursor().shape() == QtCore.Qt.CursorShape.OpenHandCursor
    assert (node.view.scenePos().x(), node.view.scenePos().y()) == node_before
    assert stack.count() == before_count


def test_middle_double_click_keeps_panning(studio_graph, qt_app):
    graph, viewer, _stack = studio_graph
    node = _add_node(graph, qt_app)
    _center_on(viewer, qt_app, (0, 300))
    rect = _node_rect(viewer, node)
    start = rect.center()
    end = QtCore.QPoint(start.x() + 60, start.y() + 30)
    _drag(viewer, qt_app, start, 60, 30)
    before = _view_center(viewer)
    _send_mouse(viewer, QtCore.QEvent.Type.MouseButtonDblClick, end, button=QtCore.Qt.MouseButton.MiddleButton)
    _pump(qt_app, 2)
    assert viewer._middle_panning is True
    target = QtCore.QPoint(end.x() + 60, end.y() + 30)
    _send_mouse(viewer, QtCore.QEvent.Type.MouseMove, target, button=QtCore.Qt.MouseButton.MiddleButton)
    _pump(qt_app, 2)
    after = _view_center(viewer)
    _assert_panned((after.x() - before.x(), after.y() - before.y()), 60, 30)
    _send_mouse(viewer, QtCore.QEvent.Type.MouseButtonRelease, target, button=QtCore.Qt.MouseButton.MiddleButton)
    _pump(qt_app, 2)
    assert viewer._middle_panning is False
    assert viewer.MMB_state is False


# ---------------------------------------------------------------------------
# 应用级过滤器 / 快捷键（MainWindow）层
# ---------------------------------------------------------------------------


def _key(kind, repeat=False):
    return QtGui.QKeyEvent(
        kind, QtCore.Qt.Key.Key_Space, QtCore.Qt.KeyboardModifier.NoModifier, " ", repeat, 1
    )


def _send_space(window, app, press=True, repeat=False):
    kind = QtCore.QEvent.Type.KeyPress if press else QtCore.QEvent.Type.KeyRelease
    return window.eventFilter(window, _key(kind, repeat))


def test_space_press_arms_and_release_disarms_without_toggling_auto(window, qt_app):
    viewer = window.graph.viewer()
    assert viewer.space_pan_armed() is False
    assert _send_space(window, qt_app, press=True) is True
    assert viewer.space_pan_armed() is True
    assert window.auto_action.isChecked() is False
    assert _send_space(window, qt_app, press=False) is True
    assert viewer.space_pan_armed() is False
    assert window.auto_action.isChecked() is False


def test_space_auto_repeat_does_not_flip_state(window, qt_app):
    viewer = window.graph.viewer()
    assert _send_space(window, qt_app, press=True, repeat=False) is True
    for _ in range(5):
        assert _send_space(window, qt_app, press=True, repeat=True) is True
    assert viewer.space_pan_armed() is True
    assert window.auto_action.isChecked() is False
    _send_space(window, qt_app, press=False)


def test_space_belongs_to_focused_text_field(window, qt_app):
    viewer = window.graph.viewer()
    window.library_filter.setFocus()
    _pump(qt_app)
    assert isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit)
    assert _send_space(window, qt_app, press=True) is False
    assert viewer.space_pan_armed() is False
    assert window.auto_action.isChecked() is False


def test_space_belongs_to_focused_button(window, qt_app):
    viewer = window.graph.viewer()
    button = next(
        b for buttons in window.node_category_buttons.values() for b in buttons if b.isVisible()
    )
    button.setFocus()
    _pump(qt_app)
    assert isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QAbstractButton)
    assert _send_space(window, qt_app, press=True) is False
    assert viewer.space_pan_armed() is False


def test_space_belongs_to_inline_title_editing(window, qt_app):
    """节点标题就地编辑（QGraphicsTextItem，焦点项不是 QLineEdit）时空格留给输入。"""
    viewer = window.graph.viewer()
    node = window.graph.create_node("anime_gif.BlankSequenceNode", name="空白序列", pos=[0, 0])
    _pump(qt_app)
    text_item = node.view._text_item
    text_item.set_editable(True)
    text_item.setFocus()
    _pump(qt_app)
    assert viewer.is_editing_text() is True
    assert _send_space(window, qt_app, press=True) is False
    assert viewer.space_pan_armed() is False
    assert window.auto_action.isChecked() is False
    text_item.set_editable(False)
    _pump(qt_app)
    assert viewer.is_editing_text() is False


def test_window_deactivate_disarms_space_pan(window, qt_app):
    viewer = window.graph.viewer()
    _send_space(window, qt_app, press=True)
    assert viewer.space_pan_armed() is True
    window.eventFilter(window, QtCore.QEvent(QtCore.QEvent.Type.WindowDeactivate))
    assert viewer.space_pan_armed() is False


def test_auto_action_shortcut_is_f5(window):
    assert [seq.toString() for seq in window.auto_action.shortcuts()] == ["F5"]
    before = window.auto_action.isChecked()
    window.auto_action.trigger()
    assert window.auto_action.isChecked() is (not before)
    window.auto_action.trigger()
    assert window.auto_action.isChecked() is before


def test_auto_toggles_from_f5_through_action_not_space(window, qt_app):
    """空格不再切换自动；自动只由动作（F5 / 工具栏按钮）切换。"""
    assert window.auto_action.isChecked() is False
    _send_space(window, qt_app, press=True)
    _send_space(window, qt_app, press=False)
    assert window.auto_action.isChecked() is False
    window.auto_action.trigger()
    assert window.auto_action.isChecked() is True
    assert window.auto_mode is True
    window.auto_action.trigger()
    assert window.auto_action.isChecked() is False
    assert window.auto_mode is False


def test_middle_drag_over_node_pans_in_main_window(window, qt_app):
    viewer = window.graph.viewer()
    node = window.graph.create_node("anime_gif.BlankSequenceNode", name="空白序列", pos=[0, 400])
    _pump(qt_app)
    viewer.centerOn(QtCore.QPointF(0, 400))
    _pump(qt_app)
    rect = _node_rect(viewer, node)
    before = _view_center(viewer)
    _drag(viewer, qt_app, rect.center(), 80, 50)
    after = _view_center(viewer)
    _assert_panned((after.x() - before.x(), after.y() - before.y()), 80, 50)
