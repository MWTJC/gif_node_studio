"""外部文件拖放到输入节点自动识别路径（双层：画布视图层 + 面板层，ADR-0205）。

- core.file_drop.resolve_dropped_path：按目标输入节点类型校验扩展名/数量（纯函数）；
- 画布视图层：StudioViewer 接受落在输入节点（标题栏等画布可见区域）的文件拖放并
  发 files_dropped → MainWindow 按节点类型写入 path（走撤销栈 + 面板同步）；
  落点为空画布/非输入节点 → 回落库默认行为（会话 JSON 导入）；
- 面板层：MainWindow 全局事件过滤器拦截落在输入节点面板（独立顶层窗口）的拖放；
- 不匹配类型/多文件/文件夹 → 状态栏中文拒绝提示，不改路径。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from gif_node_studio.core.file_drop import is_file_drop_target, resolve_dropped_path

pytestmark = pytest.mark.decision("205")


def _touch(tmp_path, name):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def _mime(paths):
    mime = QtCore.QMimeData()
    mime.setUrls([QtCore.QUrl.fromLocalFile(str(p)) for p in paths])
    return mime


def _drop_event(paths, pos=QtCore.QPoint(5, 5)):
    mime = _mime(paths)
    event = QtGui.QDropEvent(
        QtCore.QPointF(pos),
        QtCore.Qt.DropAction.CopyAction,
        mime,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    event._keep_mime = mime  # 防止临时 QMimeData 被回收（事件只持裸指针）
    return event


def _drag_event(paths, pos=QtCore.QPoint(5, 5)):
    mime = _mime(paths)
    event = QtGui.QDragEnterEvent(
        pos,
        QtCore.Qt.DropAction.CopyAction,
        mime,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    event._keep_mime = mime
    return event


# --------------------------------------------------------------------------
# 纯函数识别规则
# --------------------------------------------------------------------------


def test_resolve_rules_by_target_kind(tmp_path):
    mp4 = _touch(tmp_path, "clip.mp4")
    gif = _touch(tmp_path, "anim.gif")
    ico = _touch(tmp_path, "app.ico")
    png_b = _touch(tmp_path, "seq_b.png")
    png_a = _touch(tmp_path, "seq_a.png")

    assert resolve_dropped_path("video_input", [str(mp4)]) == (str(mp4), None)
    assert resolve_dropped_path("gif_input", [str(gif)]) == (str(gif), None)
    assert resolve_dropped_path("ico_input", [str(ico)]) == (str(ico), None)
    # 图片序列：多张取排序首张（序列首图语义）
    value, reason = resolve_dropped_path("image_sequence_input", [str(png_b), str(png_a)])
    assert reason is None and value == str(png_a)

    # 不匹配 / 多文件 / 文件夹 → 中文拒绝原因
    value, reason = resolve_dropped_path("gif_input", [str(mp4)])
    assert value is None and "GIF 输入" in reason and "只接受" in reason
    value, reason = resolve_dropped_path("gif_input", [str(gif), str(gif)])
    assert value is None and "只接受 1 个" in reason
    value, reason = resolve_dropped_path("video_input", [str(tmp_path)])
    assert value is None and "文件夹" in reason
    value, reason = resolve_dropped_path("image_sequence_input", [str(png_a), str(mp4)])
    assert value is None and "只接受" in reason
    assert resolve_dropped_path("blank_sequence", [str(png_a)])[1] == "该节点不接受文件拖入"
    assert is_file_drop_target("video_input") and not is_file_drop_target("blank_sequence")


# --------------------------------------------------------------------------
# 面板层（独立顶层窗口上的拖放，经 MainWindow 全局事件过滤器）
# --------------------------------------------------------------------------


def test_panel_drop_accepts_and_sets_path(make_window, tmp_path):
    window = make_window()
    node = window.create_node("video_input")
    file = _touch(tmp_path, "movie.mp4")
    target = node.panel.widgets["path"].edit

    enter = _drag_event([file])
    QtWidgets.QApplication.sendEvent(target, enter)
    accepted = bool(enter.isAccepted())
    assert accepted, "DragEnter 应被接受（光标在输入节点面板上）"

    QtWidgets.QApplication.sendEvent(target, _drop_event([file]))
    assert Path(node.get_property("path")) == file
    assert Path(node.params["path"]) == file
    assert Path(node.panel.widgets["path"].edit.text()) == file
    message = window.statusBar().currentMessage()
    assert "已载入路径" in message


def test_panel_drop_rejects_mismatched_type_with_hint(make_window, tmp_path):
    window = make_window()
    node = window.create_node("gif_input")
    file = _touch(tmp_path, "movie.mp4")
    QtWidgets.QApplication.sendEvent(node.panel.widgets["path"].edit, _drop_event([file]))
    assert node.get_property("path") == ""
    message = window.statusBar().currentMessage()
    assert "未接受拖入文件" in message and "只接受" in message


def test_dropped_path_goes_through_undo_stack(make_window, tmp_path):
    window = make_window()
    node = window.create_node("gif_input")
    file = _touch(tmp_path, "anim.gif")
    QtWidgets.QApplication.sendEvent(node.panel.widgets["path"].edit, _drop_event([file]))
    assert Path(node.get_property("path")) == file
    window.graph.undo_stack().undo()
    assert node.get_property("path") == ""
    assert node.params["path"] == ""


# --------------------------------------------------------------------------
# 画布视图层（节点标题栏等画布可见区域的落点 → StudioViewer.files_dropped）
# --------------------------------------------------------------------------


def test_viewer_drop_on_input_node_sets_path(make_window, tmp_path):
    window = make_window()
    node = window.create_node("image_sequence_input")
    file_b = _touch(tmp_path, "seq_b.png")
    file_a = _touch(tmp_path, "seq_a.png")
    viewer = window.graph.viewer()
    scene_pos = node.view.mapToScene(node.view.boundingRect().center())
    assert viewer._file_drop_target_at(QtCore.QPointF(scene_pos)) is True

    viewport_point = viewer.mapFromScene(scene_pos)
    viewer.dropEvent(_drop_event([file_b, file_a], pos=viewport_point))
    assert Path(node.get_property("path")) == file_a


def test_viewer_ignores_empty_canvas_and_non_input_nodes(make_window, tmp_path):
    window = make_window()
    non_input = window.create_node("blank_sequence")
    viewer = window.graph.viewer()
    non_input_center = non_input.view.mapToScene(non_input.view.boundingRect().center())
    assert viewer._file_drop_target_at(QtCore.QPointF(non_input_center)) is False
    assert viewer._file_drop_target_at(QtCore.QPointF(99999.0, 99999.0)) is False


def test_apply_dropped_files_updates_panel_text(make_window, tmp_path):
    window = make_window()
    node = window.create_node("ico_input")
    file = _touch(tmp_path, "app.ico")
    window._apply_dropped_files(node, [str(file)])
    assert Path(node.get_property("path")) == file
    assert Path(node.panel.widgets["path"].edit.text()) == file
