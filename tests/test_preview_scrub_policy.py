"""逐帧查看判据（ADR-0144）守护测试。

规则：**通常类型的序列型节点默认都能逐帧查看**——`PanelSpec(scrub_frames=True)`
（帧滑条）或接管型拖拽控件（`TakeoverParam`，裁剪框/胶片条）。豁免只有两类，且必须
登记在 ADR-0144 的表里：

- 产物本身可播放 → 用**播放真实产物**代替滑条（GIF 合成 ×3、GIF 优化、WebP、APNG）；
- 接管控件占据预览区且参数逐帧同构（`sequence_crop`）、或产物是度量视图
  （`artifact_metrics`，热力图无逐帧对象）。

本测试同时守护「产物是帧目录」的导出节点（`png_export`）的帧通路：`execute` 返回文件
元组，`ui._feed_sequence_frames` 必须把它当帧列表喂滑条（否则滑条无帧可喂、预览也空）。
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image
from PySide6 import QtWidgets

from gif_node_studio.nodes.definitions import PanelSpec, PortType, TakeoverParam
from gif_node_studio.nodes.registry import NODE_CLASSES
from gif_node_studio.ui.ui import _feed_sequence_frames, _frame_path_list

# ADR-0144 登记表的豁免项（改动必须同步决策文档，否则这里会拦下）
FRAME_VIEW_EXEMPT = {
    # ① 产物本身可播放 → 播放代替滑条
    "gif_export",
    "gif_export_ffmpeg",
    "gif_export_gifski",
    "gif_optimize",
    "webp_export",
    "apng_export",
    # ② 接管控件占预览区 + 参数逐帧同构 / 度量视图
    "sequence_crop",
    "artifact_metrics",
}

pytestmark = pytest.mark.decision("144")


@pytest.fixture(scope="module")
def qt_app():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app


@pytest.fixture(scope="module")
def definitions(qt_app):
    """kind → NodeDefinition（实例化一次，注册表语义与运行时一致）。"""
    return {cls().definition.kind: cls().definition for cls in NODE_CLASSES}


def _carries_sequence(definition) -> bool:
    return any(
        port.type is PortType.SEQUENCE for port in (*definition.inputs, *definition.outputs)
    )


def test_sequence_nodes_offer_frame_viewing(definitions):
    missing = []
    for kind, definition in definitions.items():
        if not _carries_sequence(definition) or kind in FRAME_VIEW_EXEMPT:
            continue
        has_slider = definition.panel.scrub_frames
        has_takeover = any(isinstance(param, TakeoverParam) for param in definition.params)
        if not (has_slider or has_takeover):
            missing.append(kind)
    assert not missing, f"以下序列节点既无帧滑条也无接管控件（ADR-0144）：{missing}"


def test_early_nodes_declare_scrub(definitions):
    """早期遗漏的三个人工处理节点已补帧滑条（原 docstring 已写、声明缺失）。"""
    for kind in ("brightness", "saturation", "color_balance"):
        assert definitions[kind].panel.scrub_frames is True, kind


def test_png_export_declares_slider(definitions):
    spec = definitions["png_export"].panel
    assert isinstance(spec, PanelSpec)
    assert spec.scrub_frames is True, "PNG 导出产物是帧目录，必须给帧滑条"
    assert spec.export_enabled is True


def test_frame_path_list_shape():
    frames = ["a.png", "b.PNG", Path("c.jpg")]
    assert _frame_path_list(tuple(frames)) == ["a.png", "b.PNG", "c.jpg"]
    # 非帧列表形态一律 None（保持原「清空滑条」行为）
    assert _frame_path_list(("a.gif",)) is None
    assert _frame_path_list(({"a": 1},)) is None
    assert _frame_path_list(()) is None
    assert _frame_path_list("a.png") is None


def test_feed_sequence_frames_accepts_frame_files(qt_app, tmp_path):
    from gif_node_studio.nodes.registry import node_class_by_kind

    node = node_class_by_kind("png_export")()
    panel = node.create_panel()
    paths = []
    for index in range(3):
        frame = tmp_path / f"frame_{index:06d}.png"
        Image.new("RGBA", (12, 10), (10 * index, 40, 30, 255)).save(frame)
        paths.append(str(frame))

    _feed_sequence_frames(panel, tuple(paths))
    assert panel.frame_slider.isEnabled() is True
    assert (panel.frame_slider.minimum(), panel.frame_slider.maximum()) == (0, 2)
    label = panel.frame_label.text()
    assert "1" in label and "3" in label, f"帧标签应显示当前帧号与总帧数（实际 {label!r}）"
    assert panel.preview._content is not None, "喂帧后预览应显示首帧"

    # 非帧列表（例如 GIF 路径元组）→ 清空，避免「串台」
    _feed_sequence_frames(panel, (str(tmp_path / "movie.gif"),))
    assert panel.frame_slider.isEnabled() is False
    assert not any(ch.isdigit() for ch in panel.frame_label.text()), "清空后标签不应残留帧号"


def test_preview_path_reads_frame_list(qt_app, tmp_path):
    """帧文件列表形态的结果 → 预览路径取首个存在的帧（不再空白）。"""
    from gif_node_studio.ui import ui as ui_module
    from gif_node_studio.ui.settings_manager import SettingsManager

    workspace = tmp_path / "cache"
    window = ui_module.MainWindow(
        workspace=str(workspace),
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )
    try:
        node = window.graph.create_node("anime_gif.PngExportNode")
        frames = []
        for index in range(2):
            frame = tmp_path / f"out_{index:06d}.png"
            Image.new("RGBA", (10, 10), (0, 0, 0, 255)).save(frame)
            frames.append(str(frame))
        node.output_data = tuple(frames)
        resolved = window.preview_path_for_node(node)
        assert resolved == Path(frames[0])
    finally:
        window.worker.shutdown()
