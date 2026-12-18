"""1:1 预览框「只放不缩」下限（ADR-0166）：节点尺寸与预览内容解耦。

背景：1:1 预览框 = 素材物理像素 ÷ 当前 DPR；小素材（如 120×80 的 GIF 合成产物）
会把框（进而节点板）缩到比空载 200×200 更小。节点尺寸是智能布局的输入、
又是背景框归属（几何严格包含）与存盘的几何来源，运行前后/存盘读盘尺寸不一致
→ 读盘后节点变大溢出背景框、或被判定不在背景框内（踢出组）。

修复：1:1 框 = max(素材尺寸, 空载框 _fit_box)（只放不缩），小素材在框内居中
且设备像素对齐（1:1 逐位像素语义不变）。

覆盖：
- CheckerPreviewLabel：小素材保持 200×200、大素材照旧撑框、清空复位、仅尺寸
  变化才发 geometry_changed；1:1 绘制目标居中且设备像素对齐（DPR 1.25）；
- CropOverlayWidget：小图保持 200×200、_content_rect 居中、大图照旧撑框；
- 端到端：GIF 合成节点运行（小 GIF 预览）→ 布局 → 存盘 → 读盘（不运行）→
  再次布局，节点仍在背景框内、读盘尺寸回到空载尺寸（不再依赖运行状态）。

QApplication 必须先于任何节点定义实例化（offscreen）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtCore, QtGui, QtWidgets

from gif_node_studio.nodes.crop_overlay import CropOverlayWidget
from gif_node_studio.nodes.preview_widgets import CheckerPreviewLabel

pytestmark = pytest.mark.decision("166")


@pytest.fixture(scope="module")
def qt_app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _pixmap(w: int, h: int, rgb: tuple[int, int, int]) -> QtGui.QPixmap:
    pixmap = QtGui.QPixmap(w, h)
    pixmap.fill(QtGui.QColor(*rgb))
    return pixmap


# ---------------------------------------------------------------------------
# CheckerPreviewLabel：1:1 只放不缩
# ---------------------------------------------------------------------------


@pytest.mark.decision("86")
def test_preview_label_small_content_keeps_fit_box(qt_app):
    """小素材（120×80）不缩小 1:1 预览框：框保持空载 200×200，内容居中。"""
    label = CheckerPreviewLabel("无预览")
    label.set_fit_box(200, 200)
    assert label.size() == QtCore.QSize(200, 200)

    changed = []
    label.geometry_changed.connect(lambda: changed.append(1))
    label.set_content(_pixmap(120, 80, (200, 30, 30)))
    assert label.size() == QtCore.QSize(200, 200), "小素材不得把 1:1 框缩到空载框以下"
    assert changed == [], "尺寸没变不应发 geometry_changed（避免节点重排风暴）"
    assert label._target_1to1() == QtCore.QRectF(40.0, 60.0, 120.0, 80.0)


@pytest.mark.decision("86")
def test_preview_label_big_content_still_grows_and_clears(qt_app):
    """大素材照旧撑框（640×360），清空回空载 200×200；尺寸变化才发信号。"""
    label = CheckerPreviewLabel("无预览")
    label.set_fit_box(200, 200)
    changed = []
    label.geometry_changed.connect(lambda: changed.append(1))

    label.set_content(_pixmap(640, 360, (30, 200, 30)))
    assert label.size() == QtCore.QSize(640, 360)
    assert label._target_1to1() == QtCore.QRectF(0.0, 0.0, 640.0, 360.0)
    assert changed == [1]

    # 换同尺寸帧（GIF 逐帧）：无尺寸变化 → 不再发信号
    label.set_content(_pixmap(640, 360, (30, 100, 30)))
    assert changed == [1]

    # 换小素材：框回到空载框（尺寸变化 → 发信号）
    label.set_content(_pixmap(120, 80, (200, 30, 30)))
    assert label.size() == QtCore.QSize(200, 200)
    assert changed == [1, 1]

    label.clear_content()
    assert label.size() == QtCore.QSize(200, 200)


@pytest.mark.decision("86")
def test_preview_label_1to1_paint_centered_and_device_aligned(qt_app):
    """1:1 绘制：小素材居中且设备像素对齐（DPR 1.25 下偏移为整数设备像素）。"""
    label = CheckerPreviewLabel("无预览")
    label.set_fit_box(200, 200)
    label.set_content(_pixmap(120, 80, (200, 30, 30)))

    image = label.grab().toImage()
    # 内容居中：中心像素是内容色；左上角（内容外）是背景色
    assert image.pixelColor(100, 100).getRgb()[:3] == (200, 30, 30)
    assert image.pixelColor(2, 2).getRgb()[:3] == QtGui.QColor(CheckerPreviewLabel.DEFAULT_BG).getRgb()[:3]

    # DPR 1.25：内容 96×64，居中偏移 (200×1.25 − 120) / 2 = 65 设备像素 → 52 逻辑
    label.refresh_dpr(1.25)
    rect = label._target_1to1()
    assert label.size() == QtCore.QSize(200, 200)
    assert rect == QtCore.QRectF(52.0, 68.0, 96.0, 64.0)
    assert rect.x() * 1.25 == int(rect.x() * 1.25), "1:1 内容偏移必须落在整设备像素上"
    assert rect.y() * 1.25 == int(rect.y() * 1.25)


# ---------------------------------------------------------------------------
# CropOverlayWidget（画面裁剪画布）：同款只放不缩
# ---------------------------------------------------------------------------


@pytest.mark.decision("95")
def test_crop_canvas_small_image_keeps_min_size_and_centers(qt_app, tmp_path):
    """小图（120×80）不缩小裁剪画布：画布保持 200×200，内容矩形居中。"""
    pytest.importorskip("PIL")
    from PIL import Image

    small = tmp_path / "small.png"
    Image.new("RGB", (120, 80), (200, 30, 30)).save(small)
    big = tmp_path / "big.png"
    Image.new("RGB", (640, 360), (30, 200, 30)).save(big)

    canvas = CropOverlayWidget()
    assert canvas.size() == QtCore.QSize(200, 200)

    canvas.set_image(str(small))
    assert canvas.size() == QtCore.QSize(200, 200), "小图不得把画布缩到空载尺寸以下"
    assert canvas._content_rect() == QtCore.QRectF(40.0, 60.0, 120.0, 80.0)

    canvas.set_image(str(big))
    assert canvas.size() == QtCore.QSize(640, 360), "大图照旧撑框"
    assert canvas._content_rect() == QtCore.QRectF(0.0, 0.0, 640.0, 360.0)

    canvas.set_image(str(small))
    assert canvas.size() == QtCore.QSize(200, 200)
    assert canvas._content_rect() == QtCore.QRectF(40.0, 60.0, 120.0, 80.0)

    canvas.set_image(None)
    assert canvas.size() == QtCore.QSize(200, 200)


# ---------------------------------------------------------------------------
# 端到端：运行 → 布局 → 存盘 → 读盘（不运行）→ 再布局，节点不脱离背景框
# ---------------------------------------------------------------------------


@pytest.fixture()
def graph(qt_app):
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.backdrop import EditableBackdropNode
    from gif_node_studio.nodes.export_nodes import GifExportNode

    g = NodeGraph()
    factory = g.node_factory
    factory.clear_registered_nodes()
    g.register_node(EditableBackdropNode, alias="Backdrop")
    g.register_node(GifExportNode)
    return g


def _inside(node, backdrop) -> bool:
    bx, by = backdrop.x_pos(), backdrop.y_pos()
    bw, bh = backdrop.view.width, backdrop.view.height
    return (
        bx - 1e-6 <= node.x_pos()
        and by - 1e-6 <= node.y_pos()
        and node.x_pos() + node.view.width <= bx + bw + 1e-6
        and node.y_pos() + node.view.height <= by + bh + 1e-6
    )


def _small_gif(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    path = tmp_path / "small.gif"
    frames = [Image.new("P", (120, 80), i * 40) for i in range(4)]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=80, loop=0, optimize=False)
    return path


def test_small_gif_preview_keeps_node_size_across_layout_save_load(qt_app, graph, tmp_path, monkeypatch):
    """GIF 合成节点：小 GIF 预览不缩小节点；布局→存盘→读盘→再布局仍在背景框内。"""
    monkeypatch.setenv("GIF_NS_LAYOUT", "elk")
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.backdrop import EditableBackdropNode
    from gif_node_studio.nodes.export_nodes import GifExportNode
    from gif_node_studio.ui.hotkeys.hotkey_functions import layout_graph_smart

    gif = _small_gif(tmp_path)
    node = graph.create_node(GifExportNode.type_, name="GIF 合成", pos=[100, 100])
    empty_size = (node.view.width, node.view.height)

    # 模拟运行：1:1 预览框喂入 120×80 的 GIF（空载框 200×200 是下限）
    node.panel.show_preview(str(gif))
    node.panel.show_runtime_info(0.4, 1024)
    assert node.panel.preview.size() == QtCore.QSize(200, 200), "小 GIF 不得缩小 1:1 预览框"
    assert node.view.width == pytest.approx(empty_size[0]), "节点宽度不应随小 GIF 预览变化"
    assert node.view.height >= empty_size[1] - 1e-6, "节点高度不应随小 GIF 预览变小"

    backdrop = graph.create_node(EditableBackdropNode.type_, name="背景", pos=[40, 40])
    backdrop.set_property("width", 600)
    backdrop.set_property("height", 600)
    assert _inside(node, backdrop)

    # 布局 → 存盘
    layout_graph_smart(graph)
    assert _inside(node, backdrop), "布局后节点应在背景框内"
    data = graph.serialize_session()

    # 读盘（不运行，预览为空 → 空载尺寸）
    g2 = NodeGraph()
    factory2 = g2.node_factory
    factory2.clear_registered_nodes()
    g2.register_node(EditableBackdropNode, alias="Backdrop")
    g2.register_node(GifExportNode)
    g2.deserialize_session(data)
    loaded = [n for n in g2.all_nodes() if not isinstance(n, EditableBackdropNode)][0]
    loaded_backdrop = [n for n in g2.all_nodes() if isinstance(n, EditableBackdropNode)][0]
    assert (loaded.view.width, loaded.view.height) == pytest.approx(empty_size)
    assert _inside(loaded, loaded_backdrop), "读盘后节点不得溢出背景框"

    # 不经运行直接再布局：成员仍被认作在背景框内（不被踢出组）
    layout_graph_smart(g2)
    assert _inside(loaded, loaded_backdrop), "读盘后直接布局：节点被误判为不在背景框内"
