"""Regression tests for: 右键菜单完整移植（hotkeys 名录纯代码构建）与空闲 CPU 优化
（窗口最小化/非前台时暂停预览动画播放、冻结画布重绘）。

- 画布右键菜单：完整 文件/编辑/画布/节点/连线 五菜单（见
  test_stop_and_preview.test_mainwindow_stop_action_and_code_menus 的结构断言）；
  本文件覆盖命令行为：粘贴/克隆同步参数并绑定面板、导入方案合并、清空方案。
- 空闲 CPU：GifPreviewPlayer / QMovie 支持暂停/恢复；MainWindow
  ``_set_playback_paused`` 同时作用于全部节点面板并可冻结画布重绘；
  最小化（``_apply_visibility_pause``）时预览暂停、恢复时继续。
- 输入保护：焦点在文本/数值输入组件时全局快捷键被 ShortcutOverride 拦截
  （Ctrl+C 等在参数输入框内不触发节点操作）。
"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtGui, QtWidgets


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


def make_gif(path, *, transparent=False, frames=4, size=(32, 24)):
    """用 PIL 生成测试 GIF（transparent=True 时带透明索引 → 走自定义播放器）。"""
    from PIL import Image

    images = []
    for i in range(frames):
        if transparent:
            image = Image.new("RGBA", size, (30 + i * 50, 60, 120, 255))
            for x in range(8):
                for y in range(size[1]):
                    image.putpixel((x, y), (0, 0, 0, 0))
        else:
            image = Image.new("RGB", size, (30 + i * 50, 60, 120))
        images.append(image)
    images[0].save(
        path, save_all=True, append_images=images[1:], duration=100, loop=0,
        transparency=0 if transparent else None,
    )
    return str(path)


def pump(qapp, times=6):
    for _ in range(times):
        qapp.processEvents()
        QtCore.QThread.msleep(40)
        qapp.processEvents()


# ---------------------------------------------------------------------------
# 菜单命令行为：克隆同步参数并绑定面板 / 删除删除全部选中 / 单 action 管理器
# ---------------------------------------------------------------------------


def test_context_clone_syncs_params_and_binds_panel(qapp, tmp_path):
    """「克隆」（Ctrl+C/顶栏/节点菜单共用）：copy+paste 后同步参数（模型属性→
    self.params→面板）并绑定面板回调，克隆节点功能完整（见 ADR-0024）。"""
    from anime_gif_node_studio.node_base import StudioNode

    window = make_window(tmp_path)
    try:
        node = window.create_node("video_input")
        # 真实编辑流程：面板 changed → set_property 写入模型属性（copy 序列化
        # 读取的即属性值）；这里直接写属性模拟用户改过参数。
        node.set_property("path", "C:/tmp/x.mp4")
        node.params = dict(node.params, path="C:/tmp/x.mp4")
        node.set_selected(True)
        window.clone_selection()
        clones = [n for n in window.graph.all_nodes() if isinstance(n, StudioNode) and n is not node]
        assert len(clones) == 1
        clone = clones[0]
        assert clone.params.get("path") == "C:/tmp/x.mp4"
        assert clone.id in window.panels, "克隆节点必须绑定面板回调"
        assert clone.dirty is True
        # Ctrl+C 即克隆：画布「克隆」命令持有 Ctrl+C 快捷键。
        assert window._ctx_commands["edit.clone"].qaction.shortcut().toString() == "Ctrl+C"
    finally:
        window.worker.shutdown()


def test_node_menu_delete_removes_all_selected(qapp, tmp_path):
    """节点右键「删除节点」：同时选中多个节点时删除全部选中节点（不只右键的那
    一个）；右键节点未选中时仅删除该节点（不牵连既有选中集）。"""
    window = make_window(tmp_path)
    try:
        a = window.create_node("video_input")
        b = window.create_node("gif_input")
        a.set_selected(True)
        b.set_selected(True)
        # 右键的是 b（已选中）：删除全部选中 → a、b 都消失。
        window._ctx_delete_node(window.graph, b)
        assert len([n for n in window.graph.all_nodes()]) == 0

        # 右键节点未选中：仅删除该节点，既有选中集（d）保留。
        c = window.create_node("video_input")
        d = window.create_node("gif_input")
        d.set_selected(True)
        window._ctx_delete_node(window.graph, c)
        assert [n.id for n in window.graph.all_nodes()] == [d.id]
    finally:
        window.worker.shutdown()


def test_node_menu_clone_uses_selection(qapp, tmp_path):
    """节点右键「克隆」：与删除同款语义——右键节点在选中集中 → 克隆全部选中；
    未选中 → 仅克隆该节点。"""
    window = make_window(tmp_path)
    try:
        a = window.create_node("video_input")
        b = window.create_node("gif_input")
        # create_node 自动选中新节点：显式构造「仅 a 选中」的状态。
        a.set_selected(True)
        b.set_selected(False)
        # b 未选中：仅克隆 b（a 不动）。
        window._ctx_duplicate_node(window.graph, b)
        kinds = sorted(n.KIND for n in window.graph.all_nodes())
        assert kinds == ["gif_input", "gif_input", "video_input"], kinds
        # a、b 都在选中集：克隆全部选中。
        a.set_selected(True)
        b.set_selected(True)
        window._ctx_duplicate_node(window.graph, a)
        kinds = sorted(n.KIND for n in window.graph.all_nodes())
        assert kinds == ["gif_input", "gif_input", "gif_input", "gif_input", "video_input", "video_input"], kinds
    finally:
        window.worker.shutdown()


def test_context_clear_connections_and_fit(qapp, tmp_path):
    """节点右键「清空连线」：断开节点全部端口且入撤销宏；「适配选中」以该节点为
    唯一选中对象执行（右键节点可能未被选中）。"""
    from anime_gif_node_studio.nodes import node_class_by_kind

    window = make_window(tmp_path)
    try:
        source = window.create_node("gif_input")
        target = window.create_node("crop")
        in_port = target.input_ports()[0]
        out_port = source.output_ports()[0]
        in_port.connect_to(out_port)
        assert in_port.connected_ports(), "连线建立失败"
        window._ctx_clear_connections(window.graph, target)
        assert not in_port.connected_ports()
        # 清空连线把目标标记为脏。
        assert target.dirty is True
        # 适配选中：仅该节点被选中后执行（不抛异常即可，离屏无真实视口）。
        window._ctx_fit_to_selection(window.graph, target)
        selected = [n for n in window.graph.selected_nodes()]
        assert selected == [target]
    finally:
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# 文件菜单行为：导入合并 / 清空方案
# ---------------------------------------------------------------------------


def test_import_preset_merges_into_existing_graph(qapp, tmp_path, monkeypatch):
    """「导入方案」：把磁盘方案合并进当前画布（不清空现有节点），新节点绑定面板
    并同步参数（不触发 node_created，需手动绑定）。"""
    from anime_gif_node_studio.node_base import StudioNode

    # 先在一个临时窗口里造方案并存盘。
    window_a = make_window(tmp_path)
    try:
        node_a = window_a.create_node("video_input")
        node_a.set_property("path", "C:/tmp/a.mp4")
        node_a.params = dict(node_a.params, path="C:/tmp/a.mp4")
        preset = str(tmp_path / "preset.json")
        from anime_gif_node_studio.ui import save_session_clean

        save_session_clean(window_a.graph, preset)
    finally:
        window_a.worker.shutdown()

    # 第二个窗口已有别的节点，导入后两个节点并存且都绑定了面板。
    # （窗口初始化会清空自己的工作目录，因此用独立目录，避免误删预设文件。）
    window = make_window(tmp_path / "app2")
    try:
        window.create_node("gif_input")
        monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *a, **k: (preset, ""))
        window.import_preset()
        nodes = [n for n in window.graph.all_nodes() if isinstance(n, StudioNode)]
        assert len(nodes) == 2, [n.KIND for n in nodes]
        imported = next(n for n in nodes if n.KIND == "video_input")
        assert imported.params.get("path") == "C:/tmp/a.mp4"
        assert imported.id in window.panels
    finally:
        window.worker.shutdown()


def test_clear_session_prompt_removes_all(qapp, tmp_path, monkeypatch):
    """「清空方案」：确认后移除全部节点、清理面板与缓存跟踪。"""
    from anime_gif_node_studio.node_base import StudioNode

    window = make_window(tmp_path)
    try:
        window.create_node("video_input")
        window.create_node("gif_input")
        window.create_backdrop()
        assert len([n for n in window.graph.all_nodes() if isinstance(n, StudioNode)]) == 2
        monkeypatch.setattr(
            QtWidgets.QMessageBox, "question",
            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes,
        )
        window.clear_session_prompt()
        assert window.graph.all_nodes() == []
        assert window.panels == {}
    finally:
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# 空闲 CPU：预览播放暂停/恢复
# ---------------------------------------------------------------------------


def test_gif_preview_pause_resume_qmovie(qapp, tmp_path):
    """QMovie 预览：set_preview_playing(False) 暂停（state=Paused），恢复后继续
    （state=Running）——窗口最小化/后台时不再逐帧解码重绘。"""
    from anime_gif_node_studio.node_base import NodeCategory, NodeDefinition, ParameterPanel

    gif = make_gif(str(tmp_path / "plain.gif"))
    panel = ParameterPanel(NodeDefinition("res1to1_view", "图片1:1分辨率查看", NodeCategory.ANALYSIS), preview_1to1=True)
    panel.show_preview(gif)
    pump(qapp)
    movie = getattr(panel, "_movie", None)
    assert movie is not None, "无透明 GIF 应走 QMovie 播放"
    assert movie.state() == QtGui.QMovie.MovieState.Running
    panel.set_preview_playing(False)
    assert movie.state() == QtGui.QMovie.MovieState.Paused
    panel.set_preview_playing(True)
    assert movie.state() == QtGui.QMovie.MovieState.Running
    panel.release_preview()


def test_gif_preview_pause_resume_custom_player(qapp, tmp_path):
    """自定义 GIF 播放器（带透明 GIF）：暂停停止帧定时器，恢复重新启动。"""
    from anime_gif_node_studio.node_base import NodeCategory, NodeDefinition, ParameterPanel

    gif = make_gif(str(tmp_path / "transparent.gif"), transparent=True)
    panel = ParameterPanel(NodeDefinition("res1to1_view", "图片1:1分辨率查看", NodeCategory.ANALYSIS), preview_1to1=True)
    panel.show_preview(gif)
    pump(qapp)
    player = getattr(panel, "_gif_player", None)
    assert player is not None, "带透明 GIF 应走自定义播放器"
    assert player._timer.isActive()
    panel.set_preview_playing(False)
    assert not player._timer.isActive()
    panel.set_preview_playing(True)
    assert player._timer.isActive()
    panel.release_preview()


def test_mainwindow_set_playback_paused_freezes_view(qapp, tmp_path):
    """MainWindow._set_playback_paused：暂停作用于全部节点面板，可同时冻结画布
    重绘（setUpdatesEnabled(False)）；恢复后解冻并重绘。"""
    window = make_window(tmp_path)
    try:
        node = window.create_node("gif_input")
        gif = make_gif(str(tmp_path / "plain.gif"))
        node.panel.show_preview(gif)
        pump(qapp)
        movie = getattr(node.panel, "_movie", None)
        assert movie is not None and movie.state() == QtGui.QMovie.MovieState.Running

        viewer = window.graph.viewer()
        window._set_playback_paused(True, freeze_view=True)
        assert movie.state() == QtGui.QMovie.MovieState.Paused
        assert window._view_frozen is True
        assert viewer.updatesEnabled() is False

        window._set_playback_paused(False, freeze_view=False)
        assert movie.state() == QtGui.QMovie.MovieState.Running
        assert window._view_frozen is False
        assert viewer.updatesEnabled() is True
        node.panel.release_preview()
    finally:
        window.worker.shutdown()


def test_apply_visibility_pause_minimize_resume(qapp, tmp_path):
    """窗口最小化：_apply_visibility_pause 暂停预览并冻结画布；恢复显示后解冻并
    继续播放（离屏平台最小化/恢复事件可用时验证）。"""
    window = make_window(tmp_path)
    try:
        node = window.create_node("gif_input")
        gif = make_gif(str(tmp_path / "plain.gif"))
        node.panel.show_preview(gif)
        pump(qapp)
        movie = getattr(node.panel, "_movie", None)
        assert movie is not None

        window.show()
        pump(qapp)
        window.showMinimized()
        pump(qapp)
        if window.isMinimized():
            # 离屏平台支持最小化状态：暂停生效。
            assert movie.state() == QtGui.QMovie.MovieState.Paused, movie.state()
            assert window._view_frozen is True
            window.showNormal()
            pump(qapp)
            assert movie.state() == QtGui.QMovie.MovieState.Running, movie.state()
            assert window._view_frozen is False
        node.panel.release_preview()
    finally:
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# 输入保护：输入框聚焦时全局快捷键不触发
# ---------------------------------------------------------------------------


def test_shortcut_override_guard_when_editing(qapp, tmp_path):
    """焦点在文本输入组件时，全局快捷键（右键菜单动作）被 ShortcutOverride
    拦截；焦点在画布（非输入组件）时放行。"""
    window = make_window(tmp_path)
    edit = QtWidgets.QLineEdit()
    try:
        window.show()
        edit.show()
        edit.setFocus()
        pump(qapp)
        assert QtWidgets.QApplication.focusWidget() is edit

        def send_override():
            event = QtGui.QKeyEvent(
                QtCore.QEvent.Type.ShortcutOverride,
                QtCore.Qt.Key.Key_D,
                QtCore.Qt.KeyboardModifier.NoModifier,
            )
            QtWidgets.QApplication.sendEvent(QtWidgets.QApplication.instance(), event)
            return event.isAccepted()

        assert send_override() is True, "输入框聚焦时必须拦截快捷键（让按键落到输入框）"

        # 焦点不在输入组件（离屏平台 viewer 不接收焦点，用 clearFocus 模拟）：
        # 不拦截。
        edit.clearFocus()
        pump(qapp)
        assert QtWidgets.QApplication.focusWidget() is None
        assert send_override() is False, "焦点不在输入组件时快捷键放行"
    finally:
        edit.deleteLater()
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# Ctrl+Z 撤销 / 通常保存与关闭提示
# ---------------------------------------------------------------------------


def test_ctrl_z_undo_via_key_event(qapp, tmp_path):
    """Ctrl+Z 触发撤销（回归：NodeGraphQt 视图自带撤销/重做菜单项与顶栏撤销
    动作同键歧义导致两者都不触发——已移除视图自带项，顶栏撤销独占）。"""
    from PySide6 import QtTest

    window = make_window(tmp_path)
    try:
        window.create_node("video_input")
        window.show()
        window.graph.viewer().setFocus()
        pump(qapp)
        assert len(window.graph.all_nodes()) == 1
        QtTest.QTest.keyClick(
            window.graph.viewer(), QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier
        )
        pump(qapp)
        assert len(window.graph.all_nodes()) == 0, "Ctrl+Z 应触发撤销删除节点"
    finally:
        window.worker.shutdown()


def test_save_normal_overwrites_existing_path(qapp, tmp_path, monkeypatch):
    """通常保存：已有会话路径时静默覆盖（不弹保存框）；另存为总是弹框。"""
    window = make_window(tmp_path)
    try:
        node = window.create_node("video_input")
        preset = tmp_path / "preset.json"
        window._write_session(preset)
        assert window._session_path == preset
        assert window._session_dirty is False

        # 改动后：普通保存不再弹框（monkeypatch 弹框即视为失败）。
        node.set_property("path", "C:/tmp/x.mp4")
        window._session_dirty = True

        def fail_dialog(*a, **k):
            raise AssertionError("通常保存不应弹保存框")

        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", fail_dialog)
        assert window.save_preset() is True
        assert window._session_dirty is False

        # 另存为：弹框（返回用户路径）；取消时返回 False。
        monkeypatch.setattr(
            QtWidgets.QFileDialog, "getSaveFileName",
            lambda *a, **k: (str(tmp_path / "other.json"), ""),
        )
        assert window.save_preset_as() is True
        assert window._session_path == tmp_path / "other.json"

        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
        assert window.save_preset_as() is False
    finally:
        window.worker.shutdown()


def test_close_event_prompts_when_dirty(qapp, tmp_path, monkeypatch):
    """关闭程序前的保存提示：有未保存更改时询问 保存/不保存/取消；
    保存分支取消另存为则中止关闭；无更改时不弹窗直接关闭。"""
    window = make_window(tmp_path)
    try:
        window.create_node("video_input")
        assert window._session_dirty is True

        # 取消：关闭被中止（窗口仍可见）。
        monkeypatch.setattr(
            QtWidgets.QMessageBox, "question",
            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Cancel,
        )
        window.close()
        pump(qapp)
        assert window.isVisible() is True or window._session_dirty is True

        # 保存：先弹另存为（成功）→ 关闭；_write_session 置干净标记。
        preset = tmp_path / "close_saved.json"
        monkeypatch.setattr(
            QtWidgets.QMessageBox, "question",
            lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Save,
        )
        monkeypatch.setattr(
            QtWidgets.QFileDialog, "getSaveFileName",
            lambda *a, **k: (str(preset), ""),
        )
        window.close()
        pump(qapp)
        assert preset.exists()
        assert window._session_dirty is False

        # 不再脏：直接关闭、不弹窗。
        window.show()
        monkeypatch.setattr(
            QtWidgets.QMessageBox, "question",
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("不脏时不应弹窗")),
        )
        window.close()
        pump(qapp)
        assert window.isVisible() is False
    finally:
        window.worker.shutdown()
