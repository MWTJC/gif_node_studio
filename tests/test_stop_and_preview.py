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


def test_mainwindow_stop_action_and_code_menus(qapp):
    """顶栏有「停止」按钮（默认禁用）；画布右键菜单由代码构建，仅 Graph/Nodes/Pipes。"""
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
        assert names == ["&Graph", "&Nodes", "&Pipes"], names
        # Graph 下有 Background/Layout 子菜单，Pipes 下有三种连线样式。
        graph_menu = next(item for item in menu.get_items() if item is not None and item.name() == "&Graph")
        assert [item.name() for item in graph_menu.get_items()] == ["&Background", "&Layout"]
        pipes_menu = next(item for item in menu.get_items() if item is not None and item.name() == "&Pipes")
        assert [item.name() for item in pipes_menu.get_items()] == ["Curved", "Straight", "Angle"]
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
