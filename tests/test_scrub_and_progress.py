"""Regression tests for three 2026-08 bug fixes:

1. 1:1 查看节点「串台」：先预览序列、再浏览清单项（GIF/视频）后，旧序列帧
   残留导致拖动滑条混入上一轮的帧 → ``_feed_sequence_frames`` 对不携带帧的
   结果必须清空滑条状态（``set_sequence_frames([])``）。
2. PS 式棋盘格透明背景：设置管理器新增「棋盘格」选项，预览框以固定像素
   格子平铺（图样尺寸不受预览框尺寸/长宽比影响）。
3. 节点进度指示器：QProgressBar 在不确定模式（range 0,0，fraction=None）
   下 ``text()`` 恒为空字符串 → label 不显示；文本改由独立 QLabel 承载。

Runs offscreen (same convention as the other test modules).
"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6 import QtCore, QtGui, QtWidgets

from anime_gif_node_studio.domain import SequenceArtifact


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


def make_sequence_artifact(tmp_path, frames: int, size=(4, 4), color=(100, 60, 220, 255)):
    """构造 N 帧 RGBA PNG SequenceArtifact（固定颜色）。"""
    output = tmp_path / "src_seq"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", size, color).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), size[0], size[1], True, str(output))


# ---------------------------------------------------------------------------
# 1. 「串台」：序列 → 清单项切换后滑条状态必须清空
# ---------------------------------------------------------------------------


def test_set_sequence_frames_clears_slider_on_empty(qapp, tmp_path):
    """滑条帧列表喂入后可用；喂入空列表 → 禁用滑条、复位范围/值/标签。"""
    from anime_gif_node_studio.node_base import NodeCategory, NodeDefinition, ParameterPanel

    panel = ParameterPanel(NodeDefinition("t", "t", NodeCategory.ANALYSIS), scrub_frames=True)
    frames = make_sequence_artifact(tmp_path, frames=3).frames
    panel.set_sequence_frames(frames)
    assert panel.frame_slider.isEnabled()
    assert panel.frame_slider.maximum() == 2
    assert panel._frames == list(frames)

    panel.set_sequence_frames([])
    assert not panel.frame_slider.isEnabled()
    assert panel.frame_slider.maximum() == 0
    assert panel.frame_slider.value() == 0
    assert panel._frames == []
    assert panel.frame_label.text() == "—"
    # 清空后拖动滑条：_on_scrub 越界守卫不产生任何帧切换（帧列表保持为空）
    panel.frame_slider.setValue(0)
    assert panel._frames == []
    assert not panel.frame_slider.isEnabled()


def test_feed_sequence_frames_resets_stale_frames(qapp, tmp_path):
    """「先序列后清单项」的串台回归：_feed_sequence_frames 对不带帧的结果清空滑条。"""
    from pathlib import Path

    from anime_gif_node_studio.domain import AnalysisResult
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    window = MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_scrub_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_settings_")) / "settings.ini"),
    )
    try:
        node = window.create_node("res1to1_view")
        panel = node.panel
        # 第一步：预览序列 → 滑条可用、帧已喂入。
        artifact = make_sequence_artifact(tmp_path, frames=4)
        window._feed_sequence_frames(panel, artifact)
        assert panel.frame_slider.isEnabled()
        assert len(panel._frames) == 4

        # 第二步：改浏览清单项（GIF/视频 → AnalysisResult 不带 frames）。
        gif_path = tmp_path / "preview.gif"
        gif_path.write_bytes(b"not-a-real-gif")  # 仅作为路径占位，不实际解码
        window._feed_sequence_frames(panel, AnalysisResult(gif_path, {}, frames=()))
        assert panel._frames == [], "清单项预览后旧序列帧必须清空"
        assert not panel.frame_slider.isEnabled()
        assert panel.frame_label.text() == "—"
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


def test_feed_sequence_frames_multioutput_without_sequence_clears(qapp, tmp_path):
    """MultiOutput 首个通道不是序列时同样清空（防御分支）。"""
    from pathlib import Path

    from anime_gif_node_studio.domain import AnalysisResult, MultiOutput
    from anime_gif_node_studio.node_base import NodeCategory, NodeDefinition, ParameterPanel
    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    window = MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_scrub2_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_settings_")) / "settings.ini"),
    )
    try:
        node = window.create_node("res1to1_view")
        panel = node.panel
        artifact = make_sequence_artifact(tmp_path, frames=2)
        window._feed_sequence_frames(panel, artifact)
        assert panel.frame_slider.isEnabled()

        probe = tmp_path / "probe.png"
        Image.new("RGBA", (4, 4), (1, 2, 3, 255)).save(probe)
        window._feed_sequence_frames(panel, MultiOutput({"红通道": AnalysisResult(probe, {})}))
        assert panel._frames == []
        assert not panel.frame_slider.isEnabled()
    finally:
        window._release_previews(window.graph.all_nodes())
        window.worker.shutdown()


# ---------------------------------------------------------------------------
# 2. PS 式棋盘格透明背景
# ---------------------------------------------------------------------------


def test_checker_settings_round_trip(qapp, tmp_path):
    """设置管理器：棋盘格是合法选项，可落盘往返；重置恢复默认绿幕。"""
    from anime_gif_node_studio.settings_manager import (
        ALPHA_BG,
        ALPHA_BG_CHECKER,
        ALPHA_BG_GREEN,
        SettingsManager,
    )

    assert ALPHA_BG_CHECKER in ALPHA_BG.value_set
    settings = SettingsManager(str(tmp_path / "settings.ini"))
    settings.set_alpha_bg(ALPHA_BG_CHECKER)
    assert settings.alpha_bg() == ALPHA_BG_CHECKER
    reloaded = SettingsManager(str(tmp_path / "settings.ini"))
    assert reloaded.alpha_bg() == ALPHA_BG_CHECKER  # 落盘往返
    reloaded.reset()
    assert reloaded.alpha_bg() == ALPHA_BG_GREEN    # 重置恢复默认


def test_checker_label_renders_fixed_cell(qapp):
    """棋盘格固定像素格子：200×200 与 500×300 框下格子尺寸一致（与框尺寸/长宽比无关）。"""
    from anime_gif_node_studio.node_base import CheckerPreviewLabel

    label = CheckerPreviewLabel()
    label.setFixedSize(200, 200)
    label.set_checker_enabled(True)
    label.show()
    qapp.processEvents()
    img = label.grab().toImage()
    # 瓦片：左上 8×8 灰、右上白、左下白、右下灰 → (2,2) 灰、(10,2) 白、(2,10) 白
    assert img.pixelColor(2, 2).name() == "#c8c8c8"
    assert img.pixelColor(10, 2).name() == "#ffffff"
    assert img.pixelColor(2, 10).name() == "#ffffff"
    assert img.pixelColor(10, 10).name() == "#c8c8c8"

    big = CheckerPreviewLabel()
    big.setFixedSize(500, 300)  # 不同尺寸/长宽比
    big.set_checker_enabled(True)
    big.show()
    qapp.processEvents()
    img_big = big.grab().toImage()
    assert img_big.pixelColor(2, 2).name() == "#c8c8c8"
    assert img_big.pixelColor(10, 2).name() == "#ffffff"
    # 长宽比不同也不影响格子尺寸：x=256 是 16px 瓦片的整数倍边界，
    # (258,2) 与 (2,2) 同相位（仍是灰格）——证明图样按固定像素平铺而非拉伸。
    assert img_big.pixelColor(258, 2).name() == "#c8c8c8"


def test_checker_transparent_content_shows_checker(qapp):
    """半透明内容：透明区域透出棋盘格，不透明区域显示内容本身。"""
    from anime_gif_node_studio.node_base import CheckerPreviewLabel

    content = QtGui.QPixmap(60, 40)
    content.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(content)
    painter.fillRect(20, 10, 20, 20, QtGui.QColor(255, 0, 0, 255))  # 中央不透明红块
    painter.end()

    label = CheckerPreviewLabel()
    label.setFixedSize(200, 200)
    label.set_checker_enabled(True)
    label.setPixmap(content.scaled(
        160, 160,
        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
        QtCore.Qt.TransformationMode.SmoothTransformation,
    ))
    label.show()
    qapp.processEvents()
    img = label.grab().toImage()
    # 内容红块中心 → 红色；内容左上角外（透明区）→ 棋盘格色
    red_found = any(img.pixelColor(x, y).name() == "#ff0000"
                    for y in range(0, 200, 4) for x in range(0, 200, 4))
    assert red_found, "不透明内容应直接显示"
    checker_found = any(img.pixelColor(x, y).name() in ("#ffffff", "#c8c8c8")
                        for y in range(0, 200, 4) for x in range(0, 200, 4))
    assert checker_found, "透明区域应透出棋盘格"


def test_res1to1_checker_bg_toggle(qapp):
    """1:1 查看节点：设置棋盘格 + 勾选「透明背景」→ 预览框走棋盘格（无背景色样式表）。"""
    from anime_gif_node_studio.node_base import CheckerPreviewLabel
    from anime_gif_node_studio.nodes import node_class_by_kind
    from anime_gif_node_studio.settings_manager import ALPHA_BG_CHECKER

    node = node_class_by_kind("res1to1_view")()
    assert isinstance(node.panel.preview, CheckerPreviewLabel)
    node.panel.set_preview_bg_color(ALPHA_BG_CHECKER)
    assert not node.panel.preview.checker_enabled()
    assert "14161a" in node.panel.preview.styleSheet()  # 未勾选 → 深色

    node.panel.widgets["transparent_bg"].setChecked(True)
    assert node.panel.preview.checker_enabled()
    assert "background:" not in node.panel.preview.styleSheet()  # 棋盘格由 paintEvent 绘制
    assert "border:1px solid #444" in node.panel.preview.styleSheet()

    node.panel.widgets["transparent_bg"].setChecked(False)
    assert not node.panel.preview.checker_enabled()
    assert "14161a" in node.panel.preview.styleSheet()  # 取消 → 恢复深色


# ---------------------------------------------------------------------------
# 3. 节点进度指示器：fraction=None 时 label 必须显示
# ---------------------------------------------------------------------------


def make_window():
    from pathlib import Path

    from anime_gif_node_studio.settings_manager import SettingsManager
    from anime_gif_node_studio.ui import MainWindow

    return MainWindow(
        workspace=tempfile.mkdtemp(prefix="agif_prog_"),
        settings=SettingsManager(Path(tempfile.mkdtemp(prefix="agif_settings_")) / "settings.ini"),
    )


def test_progress_none_shows_label(qapp):
    """fraction=None（不确定进度）：文本进独立标签，进度条走忙动画（range 0,0）。"""
    window = make_window()
    try:
        window._on_progress("req", None, "量化调色板")
        assert window.progress_label.text() == "量化调色板"
        assert not window.progress_label.isHidden()
        assert not window.progress_bar.isHidden()
        assert window.progress_bar.minimum() == 0 and window.progress_bar.maximum() == 0
        # QProgressBar 在忙模式下 text() 为空——label 由独立 QLabel 承载才可见
        assert window.progress_bar.text() == ""
    finally:
        window.worker.shutdown()


def test_progress_determinate_shows_label_and_value(qapp):
    """确定进度：文本标签 + 进度条百分比同步。"""
    window = make_window()
    try:
        window._on_progress("req", 0.5, "解码视频 3 帧")
        assert window.progress_label.text() == "解码视频 3 帧"
        assert window.progress_bar.value() == 50
        assert window.progress_bar.maximum() == 100
        assert not window.progress_bar.isHidden()
        assert not window.progress_label.isHidden()
        # None 之后再来确定值：文本/范围被正确替换（不残留忙模式）
        window._on_progress("req", None, "优化帧")
        assert window.progress_label.text() == "优化帧"
        assert window.progress_bar.maximum() == 0
    finally:
        window.worker.shutdown()


def test_progress_hide_hides_both(qapp):
    """隐藏进度时标签与进度条一起隐藏，范围复位。"""
    window = make_window()
    try:
        window._on_progress("req", None, "量化调色板")
        window._hide_progress()
        assert window.progress_label.isHidden()
        assert window.progress_bar.isHidden()
        assert window.progress_bar.maximum() == 100
        assert window.progress_bar.value() == 0
    finally:
        window.worker.shutdown()
