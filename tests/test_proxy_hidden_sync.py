"""proxy 模式（视野缩小）运行节点时的隐藏态 sync_geometry 回归（ADR-0167）。

背景：缩小视野到节点面板内容不绘制（NodeGraphQt proxy 模式，`set_proxy_mode(True)`
把内嵌面板整棵子树 `setVisible(False)`）后再运行节点：面板内容尺寸变化（如画面裁剪
1:1 画布跟随源图）→ `geometry_changed` → `sync_geometry`。隐藏子树里 Qt 不做布局
失效传播，`panel.adjustSize()` / `layout().activate()` / `container.adjustSize()`
全成空操作，`container.sizeHint()` 只剩「宽旧、高新」的半更新值 → 代理宽度停在旧
内容尺寸、高度已新 → 节点板宽度错、高度恰是预期值；放大回来后 `set_proxy_mode(False)`
只恢复可见性、不重排，板保持错误宽度直到下一次 `draw_node`。

修复：`EmbeddedPanelWidget.sync_geometry` 在容器不可见时先自底向上对每个有布局的
控件 `invalidate()+activate()`，把新的子控件尺寸推上去，再走原有 resize/draw_node。

覆盖：
- 画面裁剪节点：可见态喂源图的节点尺寸（基线）vs proxy 隐藏态喂同一源图的尺寸
  ——宽高逐一相等（修复前宽度停在空载 265、高度 662.2）；
- GIF 合成节点（CheckerPreviewLabel 1:1）：大 GIF 预览在隐藏态同样得出与可见态
  一致的节点尺寸；
- 隐藏态同步后放大回来（set_proxy_mode(False)）尺寸不变（不依赖后续 draw_node）。

QApplication 必须先于任何节点定义实例化（offscreen）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6 import QtWidgets

pytestmark = pytest.mark.decision("167")


@pytest.fixture(scope="module")
def qt_app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _pump(app, rounds: int = 30) -> None:
    for _ in range(rounds):
        app.processEvents()


@pytest.fixture()
def graph(qt_app):
    from NodeGraphQt import NodeGraph

    from gif_node_studio.nodes.registry import NODE_CLASSES

    g = NodeGraph()
    g.register_nodes(NODE_CLASSES)
    return g


@pytest.fixture()
def source_png(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    path = tmp_path / "source.png"
    Image.new("RGB", (640, 360), (120, 130, 140)).save(path)
    return path


def _size(node) -> tuple[float, float]:
    return node.view.width, node.view.height


def test_crop_node_hidden_sync_matches_visible_size(qt_app, graph, source_png):
    """画面裁剪：隐藏态（proxy 模式）喂源图后的节点尺寸 = 可见态基线。"""
    from gif_node_studio.nodes.process_nodes import SequenceCropNode

    visible = graph.create_node(SequenceCropNode.type_, pos=[0, 0])
    visible.panel.show_preview(str(source_png))
    _pump(qt_app)
    baseline = _size(visible)
    assert baseline[0] > 300, f"可见态基线宽度异常: {baseline}"

    hidden = graph.create_node(SequenceCropNode.type_, pos=[4000, 0])
    hidden.view.set_proxy_mode(True)          # 视野缩小：内嵌面板被隐藏
    assert not hidden.embedded.widget().isVisible()
    hidden.panel.show_preview(str(source_png))
    _pump(qt_app)
    size = _size(hidden)
    assert size[0] == pytest.approx(baseline[0]), f"隐藏态同步后节点宽度错: {size} vs {baseline}"
    assert size[1] == pytest.approx(baseline[1]), f"隐藏态同步后节点高度错: {size} vs {baseline}"

    # 放大回来（仅切可见性）：尺寸不变，不依赖后续 draw_node
    hidden.view.set_proxy_mode(False)
    _pump(qt_app)
    assert _size(hidden) == pytest.approx(baseline)


def test_gif_export_hidden_sync_keeps_preview_size(qt_app, graph, tmp_path):
    """GIF 合成（1:1 预览标签）：大 GIF 预览在隐藏态同样得出可见态尺寸。"""
    pytest.importorskip("PIL")
    from PIL import Image

    from gif_node_studio.nodes.export_nodes import GifExportNode

    gif = tmp_path / "big.gif"
    frames = [Image.new("P", (400, 300), i * 40) for i in range(4)]
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=80, loop=0, optimize=False)

    visible = graph.create_node(GifExportNode.type_, pos=[0, 0])
    visible.panel.show_preview(str(gif))
    _pump(qt_app)
    baseline = _size(visible)

    hidden = graph.create_node(GifExportNode.type_, pos=[4000, 0])
    hidden.view.set_proxy_mode(True)
    hidden.panel.show_preview(str(gif))
    _pump(qt_app)
    assert _size(hidden) == pytest.approx(baseline)
    hidden.view.set_proxy_mode(False)
    _pump(qt_app)
    assert _size(hidden) == pytest.approx(baseline)
