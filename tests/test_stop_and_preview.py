"""Regression tests for: 1:1 preview box sizing (exact material size, no
scaling), worker cancel/stop.

- 图片1:1分辨率查看：预览框完全按输入素材原始尺寸显示，不缩放、不裁剪
  （big.gif 956×488 → 框 956×488；静态大图 800×400 → 框 800×400）。
- ``ExecutionWorker.cancel()`` interrupts a running step at the next progress
  checkpoint and emits ``cancelled`` (busy returns to False).
- MainWindow toolbar has the 停止 action and the graph context menu is built
  in code (Graph/Nodes/Pipes only, no JSON file).
"""

from __future__ import annotations

import os
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtGui, QtWidgets


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


def make_panel():
    from anime_gif_node_studio.node_base import NodeCategory, NodeDefinition, ParameterPanel

    definition = NodeDefinition("res1to1_view", "图片1:1分辨率查看", NodeCategory.ANALYSIS)
    return ParameterPanel(definition, preview_1to1=True)


def pump(qapp, times=6):
    for _ in range(times):
        qapp.processEvents()
        QtCore.QThread.msleep(40)
        qapp.processEvents()


def test_show_preview_big_gif_exact_size(qapp):
    """大尺寸 GIF（big.gif 956×488）按原始尺寸 1:1 显示，不缩放。"""
    panel = make_panel()
    gif = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "gif_sample", "big.gif"))
    if not os.path.exists(gif):
        pytest.skip("gif_sample/big.gif 不存在")
    panel.show_preview(gif)
    pump(qapp)
    movie = getattr(panel, "_movie", None)
    assert movie is not None
    assert (panel.preview.width(), panel.preview.height()) == (956, 488)
    scaled = movie.currentPixmap().size()
    assert (scaled.width(), scaled.height()) == (956, 488), "QMovie 不得缩放帧"
    panel.release_preview()


def test_show_preview_small_gif_exact_size(qapp):
    """小尺寸 GIF（toki-2.gif 194×194）同样按原始尺寸 1:1 显示。"""
    panel = make_panel()
    gif = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "gif_sample", "toki-2.gif"))
    if not os.path.exists(gif):
        pytest.skip("gif_sample/toki-2.gif 不存在")
    panel.show_preview(gif)
    pump(qapp)
    assert (panel.preview.width(), panel.preview.height()) == (194, 194)
    movie = getattr(panel, "_movie", None)
    if movie is not None:
        assert (movie.currentPixmap().size().width(), movie.currentPixmap().size().height()) == (194, 194)
    panel.release_preview()


def test_show_preview_static_1to1_no_scaling(qapp, tmp_path):
    """静态大图（800×400 PNG）按原始像素尺寸 1:1 显示，不缩放不裁剪。"""
    from PIL import Image

    source = tmp_path / "big.png"
    Image.new("RGB", (800, 400), (200, 30, 30)).save(source)
    panel = make_panel()
    panel.show_preview(str(source))
    pump(qapp)
    assert (panel.preview.width(), panel.preview.height()) == (800, 400)
    pixmap = panel.preview.pixmap()
    assert pixmap is not None and not pixmap.isNull()
    assert (pixmap.width(), pixmap.height()) == (800, 400)
    panel.release_preview()
    # 释放后恢复默认 200×200 框。
    assert (panel.preview.width(), panel.preview.height()) == (200, 200)


def make_transparent_gif(path):
    """用项目自身的 GIF 合成后端生成带透明区域的 GIF（复现用户 transparent.gif 场景）。

    第 0 帧全不透明，第 1–3 帧左右各 8px 全透明、中心内容逐帧变化——
    对应「gif 合成节点导出 → 重新导入预览」的完整往返。
    """
    from PIL import Image

    from anime_gif_node_studio.backend import MediaBackend
    from anime_gif_node_studio.domain import SequenceArtifact

    backend = MediaBackend(tempfile.mkdtemp(prefix="agif_tp_"))
    output = tempfile.mkdtemp(prefix="agif_tp_src_")
    frames = []
    for i in range(4):
        image = Image.new("RGBA", (40, 24), (30 + i * 50, 60, 120, 255))
        if i >= 1:
            for x in range(8):
                for y in range(24):
                    image.putpixel((x, y), (0, 0, 0, 0))      # 左 8px 透明
                    image.putpixel((32 + x, y), (0, 0, 0, 0))  # 右 8px 透明
        target = os.path.join(output, f"frame_{i:06d}.png")
        image.save(target)
        frames.append(target)
    artifact = SequenceArtifact(tuple(frames), 40, 24, True, output)
    backend.export_gif(
        artifact, path, fps=5,
        optimize_layers=False, optimize_transparency=True,
    )
    return path


def test_transparent_gif_preview_uses_custom_player(qapp, tmp_path):
    """带透明的 GIF 预览走自定义播放器：透明区域 alpha=0（修复 QMovie 忽略透明
    色索引、把透明像素渲染为不透明调色板色的缺陷——实测第 2 帧黑色、第 3–4 帧白色）。"""
    from anime_gif_node_studio.media_info import gif_playback_info

    gif = make_transparent_gif(tmp_path / "tp.gif")
    info = gif_playback_info(gif)
    assert info is not None and info["transparent_index"] is not None  # 导出产物确实声明了透明

    panel = make_panel()  # 1:1
    panel.show_preview(gif)
    pump(qapp)
    player = getattr(panel, "_gif_player", None)
    assert player is not None, "带透明的 GIF 应走自定义播放器"
    assert (panel.preview.width(), panel.preview.height()) == (40, 24)

    def px(x, y):
        return panel.preview.pixmap().toImage().pixelColor(x, y)

    player._show(0)
    assert px(2, 12).alpha() == 255  # 第 0 帧全不透明
    for index in (1, 2, 3):
        player._show(index)
        left = px(2, 12)
        center = px(20, 12)
        assert left.alpha() == 0, (index, left)     # 透明区域真的透明
        assert center.alpha() == 255, (index, center)
        assert center.red() > 0  # 中心内容不透明

    panel.release_preview()
    assert getattr(panel, "_gif_player", None) is None
    assert (panel.preview.width(), panel.preview.height()) == (200, 200)


def test_transparent_gif_preview_scaled_preserves_alpha(qapp, tmp_path):
    """默认（200×200 固定框）面板预览带透明 GIF：缩放后仍保留透明像素。"""
    from anime_gif_node_studio.node_base import NodeCategory, NodeDefinition, ParameterPanel

    gif = make_transparent_gif(tmp_path / "tp2.gif")
    panel = ParameterPanel(NodeDefinition("t", "t", NodeCategory.ANALYSIS))  # 非 1:1
    panel.show_preview(gif)
    pump(qapp)
    player = getattr(panel, "_gif_player", None)
    assert player is not None
    assert (panel.preview.width(), panel.preview.height()) == (200, 200)
    player._show(1)
    image = panel.preview.pixmap().toImage()
    found = any(image.pixelColor(x, y).alpha() == 0 for y in range(image.height()) for x in range(image.width()))
    assert found, "缩放预览应保留透明像素（QMovie 渲染时整帧 alpha=255）"
    panel.release_preview()


def test_big_gif_preview_keeps_qmovie(qapp):
    """大 GIF（big.gif 1185 帧）仍走 QMovie 流式播放，不进入自定义播放器（预算保护）。"""
    gif = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "gif_sample", "big.gif"))
    if not os.path.exists(gif):
        pytest.skip("gif_sample/big.gif 不存在")
    panel = make_panel()
    panel.show_preview(gif)
    pump(qapp)
    assert getattr(panel, "_gif_player", None) is None
    assert getattr(panel, "_movie", None) is not None  # QMovie 流式
    assert (panel.preview.width(), panel.preview.height()) == (956, 488)
    panel.release_preview()


def test_worker_cancel_interrupts_running_step():
    """点击「停止」后：正在运行的步骤在下一个进度检查点被中断并发出 cancelled。"""
    from anime_gif_node_studio.async_worker import AsyncExecutionWorker

    worker = AsyncExecutionWorker()
    try:
        results = {"cancelled": False, "succeeded": False, "failed": False}

        def on_cancelled(request_id):
            results["cancelled"] = True

        def on_succeeded(request_id, result):
            results["succeeded"] = True

        def on_failed(request_id, message):
            results["failed"] = True

        worker.cancelled.connect(on_cancelled)
        worker.succeeded.connect(on_succeeded)
        worker.failed.connect(on_failed)

        def long_operation(step, produced, report):
            for index in range(100000):
                report(index / 100000, "长任务")
                time.sleep(0.001)
            return {"done": True}

        assert worker.submit_steps("req", [("n1", None, {}, [])], long_operation)
        time.sleep(0.3)
        assert worker.busy
        worker.cancel()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and worker.busy:
            QtCore.QCoreApplication.processEvents()
            time.sleep(0.02)
        assert not worker.busy, "取消后工作线程未退出忙状态"
        assert results["cancelled"] is True
        assert results["succeeded"] is False
        assert results["failed"] is False
    finally:
        worker.shutdown()


def test_mainwindow_menubar_lists_all_actions(qapp, tmp_path):
    """主窗口菜单栏（QMenuBar）：常规软件式多级菜单列出全部动作；
    菜单项与工具栏/右键菜单共享同一 QAction（单 action 管理器）。"""
    from pathlib import Path

    from anime_gif_node_studio.actions import ACTIONS, NODE_MENU
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    window = MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_menubar_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_menubar_s_")) / "settings.ini"),
    )
    try:
        bar = window.menuBar()
        tops = [a.text() for a in bar.actions()]
        assert tops == ["文件(&F)", "编辑(&E)", "画布(&G)", "节点(&N)", "运行(&R)", "工具(&T)"], tops

        def walk(qm):
            for a in qm.actions():
                if a.menu():
                    yield from walk(a.menu())
                elif not a.isSeparator():
                    yield a

        top_actions = list(bar.actions())  # 持有引用：避免 GC 删除 C++ 动作/菜单
        items = []
        for action in top_actions:
            if action.menu():
                items.extend(walk(action.menu()))
        by_text = {a.text(): a for a in items}
        # 常规快捷键显示在菜单项上（与单点登记的快捷键一致）。
        assert by_text["保存方案…"].shortcut().toString() == "Ctrl+S"
        assert by_text["撤销"].shortcut().toString() == "Ctrl+Z"
        assert by_text["自动"].isCheckable()
        # 单 action 管理器：菜单栏项与工具栏/右键菜单是同一 QAction。
        assert by_text["保存方案…"] is window.save_json_action
        assert by_text["克隆"] is window.clone_action
        assert by_text["删除"] is window.del_node_action
        assert by_text["撤销"] is window.undo_action
        assert by_text["重做"] is window.redo_action
        assert by_text["自动"] is window.auto_action
        assert by_text["设置"] is window.settings_action
        # 全部非节点级动作都列在菜单栏里（节点级动作依赖右键注入的 node_id）。
        node_keys = {key for _, groups in NODE_MENU for group in groups for key in group}
        bar_keys = set()
        for action in items:
            for key, adef in ACTIONS.items():
                if key in node_keys:
                    continue
                target = (
                    window._ctx_commands[key].qaction
                    if key in window._ctx_commands
                    else getattr(window, adef.alias) if adef.alias else None
                )
                if target is action:
                    bar_keys.add(key)
                    break
        missing = set(ACTIONS) - node_keys - bar_keys
        assert not missing, f"未列入菜单栏的动作: {missing}"
    finally:
        window.worker.shutdown()


def test_mainwindow_menubar_actions_trigger(qapp, tmp_path):
    """菜单栏命令触发：文件菜单「退出」经菜单栏点击走 closeEvent，窗口关闭。

    注：PySide6/shiboken 中 ``menuBar().actions()`` 返回的 QAction 包装在
    Python 侧 GC 后会把 C++ 动作及其菜单一并删除（包装即所有权），因此必须
    持有动作列表引用再访问其 menu()（见 ADR-0066）。
    """
    from pathlib import Path

    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    window = MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_menubar_t_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_menubar_ts_")) / "settings.ini"),
    )
    try:
        window._session_dirty = False  # 不弹「未保存更改」提示
        window.show()
        pump(qapp)
        assert window.isVisible() is True
        bar = window.menuBar()
        top_actions = list(bar.actions())  # 持有引用：避免 GC 删除 C++ 动作/菜单
        file_menu = next(a.menu() for a in top_actions if a.text() == "文件(&F)")
        quit_action = next(a for a in file_menu.actions() if a.text() == "退出")
        quit_action.trigger()
        pump(qapp)
        assert window.isVisible() is False, "「退出」应关闭主窗口"
    finally:
        window.worker.shutdown()


def test_mainwindow_stop_action_and_code_menus(qapp, tmp_path):
    """顶栏有「停止」按钮（默认禁用）；画布右键菜单由代码构建，完整移植
    hotkeys 名录（文件/编辑/画布/节点/连线），节点右键菜单含完整操作命令。"""
    from pathlib import Path

    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    window = MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_stop_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_settings_")) / "settings.ini"),
    )
    try:
        assert window.stop_action.text() == "停止"
        assert window.stop_action.isEnabled() is False
        menu = window.graph.get_context_menu("graph")
        names = [item.name() for item in menu.get_items() if item is not None]
        assert names == ["&文件", "&编辑", "&画布", "&节点", "&连线"], names

        # 文件菜单：打开/导入/清空/保存/另存/退出（应用语义的保存与读取）。
        file_menu = next(item for item in menu.get_items() if item is not None and item.name() == "&文件")
        assert [item.name() for item in file_menu.get_items() if item is not None] == [
            "打开方案…", "导入方案…", "清空方案…", "保存方案…", "另存方案…", "退出",
        ]
        # 编辑菜单：撤销历史/删除/选择/克隆/缩放命令齐全（复制/剪切/粘贴/
        # 提取/启用禁用已按交互直觉移除，克隆取代剪贴板操作）。
        edit_menu = next(item for item in menu.get_items() if item is not None and item.name() == "&编辑")
        edit_names = [item.name() for item in edit_menu.get_items() if item is not None]
        for expected in ("清空撤销历史", "删除", "全选", "反选", "克隆", "适配选中", "放大", "缩小", "重置缩放"):
            assert expected in edit_names, edit_names
        for removed in ("复制", "剪切", "粘贴", "提取", "启用/禁用"):
            assert removed not in edit_names, edit_names

        # 画布下有背景/布局子菜单，连线下有三种样式；节点菜单无「展开分组节点」。
        graph_menu = next(item for item in menu.get_items() if item is not None and item.name() == "&画布")
        assert [item.name() for item in graph_menu.get_items()] == ["&背景", "&布局"]
        pipes_menu = next(item for item in menu.get_items() if item is not None and item.name() == "&连线")
        assert [item.name() for item in pipes_menu.get_items()] == ["曲线", "直线", "折线"]
        nodes_menu_items = next(item for item in menu.get_items() if item is not None and item.name() == "&节点")
        node_names = [item.name() for item in nodes_menu_items.get_items() if item is not None]
        assert "展开分组节点" not in node_names, node_names

        # 节点右键菜单：StudioNode 共享 删除/克隆/清空连线/适配选中；
        # 背景框有重命名/删除。
        nodes_menu = window.graph.context_nodes_menu()
        node = window.create_node("video_input")
        sub = nodes_menu.qmenu.get_menu(node.type_, node.id)
        assert sub is not None and sub.title() == "StudioNode"
        assert [a.text() for a in sub.actions() if not a.isSeparator()] == [
            "删除节点", "克隆", "清空连线", "适配选中",
        ]
        backdrop = window.create_backdrop()
        bd_sub = nodes_menu.qmenu.get_menu(backdrop.type_, backdrop.id)
        assert bd_sub is not None and bd_sub.title() == "BackdropNode"
        assert [a.text() for a in bd_sub.actions() if not a.isSeparator()] == ["重命名背景框", "删除节点"]

        # 单 action 管理器：工具栏按钮与画布菜单命令是同一 QAction（不再有
        # 独立动作与重复快捷键）；Ctrl+Z 由顶栏撤销动作独占（视图自带项已移除）。
        assert window.save_json_action is window._ctx_commands["file.save"].qaction
        assert window.clone_action is window._ctx_commands["edit.clone"].qaction
        assert window.del_node_action is window._ctx_commands["edit.delete"].qaction
        assert window.select_all_action is window._ctx_commands["edit.select_all"].qaction
        assert window.del_node_action.shortcut().toString() == "Del"
    finally:
        window.worker.shutdown()


def test_node_run_button_interrupts_running_run(qapp):
    """运行中点击节点「运行」键 = 中断当前运行（与顶栏「停止」等价）；
    运行中该键变为红色停止图标（tooltip 停止运行），结束后恢复运行图标。"""
    from pathlib import Path

    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow
    from anime_gif_node_studio.nodes import node_class_by_kind

    window = MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_runkey_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_settings_")) / "settings.ini"),
    )
    try:
        node = window.create_node("gif_input")
        node_class = node_class_by_kind("gif_input")
        original_execute = node_class.execute

        def slow_execute(cls, inputs, params, backend):
            for index in range(100000):
                backend._progress(index / 100000, "慢任务")
                time.sleep(0.001)
            return inputs[0]

        node_class.execute = classmethod(slow_execute)
        try:
            assert node.panel.run_button.toolTip() == "运行节点"  # 空闲：qtawesome 播放图标
            window._on_node_run_clicked(node)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not window.worker.busy:
                QtCore.QCoreApplication.processEvents()
                time.sleep(0.01)
            assert window.worker.busy, "节点未进入运行状态"
            assert node.panel.run_button.toolTip() == "停止运行"  # 运行中：可中断

            results = {"cancelled": False}
            window.worker.cancelled.connect(lambda _rid: results.__setitem__("cancelled", True))
            window._on_node_run_clicked(node)  # 运行中再点运行键 = 停止
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and window.worker.busy:
                QtCore.QCoreApplication.processEvents()
                time.sleep(0.02)
            assert not window.worker.busy, "运行键未能中断运行"
            assert results["cancelled"] is True
            assert node.panel.run_button.toolTip() == "运行节点"  # 结束后恢复
        finally:
            node_class.execute = original_execute
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()
