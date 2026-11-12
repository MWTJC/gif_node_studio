"""APNG / WebP 产物预览播放（ADR-0144「输出节点展示真实产物」）回归测试。

背景：Qt 的 PNG 读取器不认 APNG 的 `acTL` 动画块（实测 `imageCount=1` /
`supportsAnimation=False`，只解首帧），因此 APNG 导出产物的预览改走 Pillow 逐帧
播放器（路线 a）；动画 WebP 则由 Qt 内置 `qwebp` 插件经 QMovie 原生播放。两者都要求：
产物**真的在播放**、透明保留、暂停/恢复受窗口可见性联动。

覆盖：
- `ApngPreviewPlayer`：逐帧回调（RGBA 字节 + 宽高）、透明像素 alpha=0、暂停/恢复/
  停止、帧数上限与内存预算拒绝、非动画 PNG（n_frames=1）拒绝；
- 面板分派：`.apng` → `_apng_player`、`.webp` → `_movie`（QMovie）；
- 端到端：`export_apng` 真实产物 → 面板播放，帧内容随帧变化、1:1 框 = 画布尺寸；
- 节点声明：可播放产物的导出节点必须 `PREVIEW_PRODUCT = True`，帧目录产物
  （`png_export`）不得声明（否则预览会把目录当文件）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image
from PySide6 import QtCore, QtWidgets

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend_export import export_apng
from gif_node_studio.nodes.preview_widgets import ApngPreviewPlayer
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

pytestmark = pytest.mark.decision("101", "144")


@pytest.fixture(scope="module")
def qt_app():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


def _spin(ms: int) -> None:
    """跑事件循环 ms 毫秒（播放器靠 QTimer 出帧）。"""
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _animated_frames(path, count: int = 4, size=(48, 32), durations=None, fmt: str = "PNG"):
    """生成动画文件：每帧一块 8px 宽色块右移，其余全透明。"""
    frames = []
    for index in range(count):
        image = Image.new("RGBA", size, (0, 0, 0, 0))
        for x in range(index * 8, index * 8 + 8):
            for y in range(8, 24):
                image.putpixel((x, y), (200, 40 + index * 20, 30, 255))
        frames.append(image)
    kwargs = {"duration": durations or 60, "loop": 0}
    if fmt == "PNG":
        frames[0].save(path, save_all=True, append_images=frames[1:], format="PNG", **kwargs)
    else:
        frames[0].save(path, save_all=True, append_images=frames[1:], **kwargs)
    return path


# ---------------------------------------------------------------------------
# ApngPreviewPlayer
# ---------------------------------------------------------------------------


def test_apng_player_plays_frames(qt_app, tmp_path):
    path = _animated_frames(tmp_path / "a.apng", durations=[60, 70, 80, 90])
    seen = []
    player = ApngPreviewPlayer()
    assert player.start(str(path), lambda raw, w, h: seen.append((raw, w, h))) is True
    assert seen, "start 后应立即显示首帧"
    _spin(400)
    player.stop()
    assert len(seen) >= 4, f"400ms 内至少应换到 4 帧（实际 {len(seen)}）"
    raw, width, height = seen[0]
    assert (width, height) == (48, 32)
    assert len(raw) == width * height * 4, "回调应为 RGBA 原始字节"
    # 首帧左上角是透明像素 → alpha 0（字节序 RGBA）
    assert raw[3] == 0


def test_apng_player_pause_resume(qt_app, tmp_path):
    path = _animated_frames(tmp_path / "b.apng", durations=50)
    seen = []
    player = ApngPreviewPlayer()
    assert player.start(str(path), lambda raw, w, h: seen.append(1)) is True
    _spin(250)
    player.pause()
    frozen = len(seen)
    _spin(300)
    assert len(seen) == frozen, "暂停后不应继续换帧"
    player.resume()
    _spin(300)
    assert len(seen) > frozen, "恢复后应继续换帧"
    player.stop()
    player.resume()  # stop 后 resume 不应崩、也不应出帧
    after = len(seen)
    _spin(150)
    assert len(seen) == after


def test_apng_player_rejects_out_of_budget(qt_app, tmp_path):
    path = _animated_frames(tmp_path / "c.apng", count=5)
    assert ApngPreviewPlayer(max_frames=2).start(str(path), lambda *a: None) is False
    assert ApngPreviewPlayer(memory_budget=100).start(str(path), lambda *a: None) is False
    # 静态 PNG（n_frames=1）不是动画产物 → 拒绝（调用方回退静态首帧）
    static = tmp_path / "static.png"
    Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(static)
    assert ApngPreviewPlayer().start(str(static), lambda *a: None) is False


# ---------------------------------------------------------------------------
# 面板分派 + 端到端（真实导出产物）
# ---------------------------------------------------------------------------


def _make_panel(kind: str):
    node = node_class_by_kind(kind)()
    panel = node.create_panel()
    panel.resize(300, 460)
    panel.show()
    return node, panel


def test_panel_dispatches_webp_to_qmovie(qt_app, tmp_path):
    path = _animated_frames(tmp_path / "d.webp", fmt="WEBP")
    _, panel = _make_panel("webp_export")
    panel.show_preview(str(path))
    movie = getattr(panel, "_movie", None)
    assert movie is not None and movie.isValid(), "动画 WebP 应走 QMovie 播放"
    frames = []
    movie.frameChanged.connect(lambda n: frames.append(n))
    _spin(300)
    panel.release_preview()
    assert len(frames) >= 3, f"WebP 应逐帧推进（实际 {len(frames)}）"


def test_panel_plays_exported_apng_product(qt_app, tmp_path):
    sources = []
    for index in range(4):
        image = Image.new("RGBA", (64, 40), (0, 0, 0, 0))
        for x in range(index * 8, index * 8 + 8):
            for y in range(10, 30):
                image.putpixel((x, y), (200, 40, 30, 255))
        path = tmp_path / f"src_{index:03d}.png"
        image.save(path)
        sources.append(str(path))
    artifact = SequenceArtifact(tuple(sources), 64, 40, True, "测试序列")
    product = tmp_path / "preview.apng"
    export_apng(lambda *a: None, artifact, product, fps=12.0, width_percent=100)
    assert product.exists()

    _, panel = _make_panel("apng_export")
    panel.show_preview(str(product))
    player = getattr(panel, "_apng_player", None)
    assert isinstance(player, ApngPreviewPlayer), "APNG 产物应走 Pillow 播放器"
    colors = []
    original = panel._on_gif_frame

    def spy(raw, w, h):
        original(raw, w, h)
        pixmap = panel.preview._content
        if pixmap is not None:
            colors.append(pixmap.toImage().pixelColor(4, 20).getRgb())

    panel._on_gif_frame = spy
    panel.show_preview(str(product))
    _spin(350)
    panel.release_preview()
    assert colors and colors[0][:3] == (200, 40, 30), "首帧像素应来自产物"
    assert any(color != colors[0] for color in colors), "产物应逐帧播放（帧内容变化）"


def test_export_nodes_declare_preview_product(qt_app):
    playable = {"gif_export", "gif_export_ffmpeg", "gif_export_gifski", "gif_optimize",
                "webp_export", "apng_export"}
    declared = {
        cls().definition.kind
        for cls in NODE_CLASSES
        if getattr(cls, "PREVIEW_PRODUCT", False)
    }
    assert declared == playable
    # 帧目录产物（不可播放）不得声明——否则预览会把目录当文件
    assert not getattr(node_class_by_kind("png_export"), "PREVIEW_PRODUCT", False)
