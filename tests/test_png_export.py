"""回归测试：格式化 PNG 输出节点改为「点击导出弹窗」（与 gif 合成节点一致）。

- 节点不再有「输出文件夹」路径参数；面板带「导出…」按钮；
- 运行把帧写入本节点工作区固定缓存 preview_frames/；
- 导出按钮弹保存框（默认文件名 sequence_，即导出文件前缀），把缓存帧复制到
  用户选择的目录，命名为 <前缀>0001.png、<前缀>0002.png…；
- 未运行 / 有未运行修改时提示先运行，不导出。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6 import QtWidgets

from anime_gif_node_studio.backend import MediaBackend
from anime_gif_node_studio.domain import SequenceArtifact
from anime_gif_node_studio.nodes import definition_by_kind, node_class_by_kind
from anime_gif_node_studio.ui import PNG_EXPORT_DEFAULT_PREFIX, MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.processEvents()


def make_sequence_artifact(tmp_path, frames: int) -> SequenceArtifact:
    output = tmp_path / "src_seq"
    output.mkdir(exist_ok=True)
    paths = []
    for index in range(frames):
        target = output / f"frame_{index:06d}.png"
        Image.new("RGBA", (8, 8), (index * 20 % 256, 0, 0, 255)).save(target)
        paths.append(str(target))
    return SequenceArtifact(tuple(paths), 8, 8, True, str(output))


def make_window(tmp_path):
    from anime_gif_node_studio.settings_manager import SettingsManager

    return MainWindow(
        workspace=str(tmp_path),
        settings=SettingsManager(str(tmp_path / "settings.ini")),
    )


def test_png_export_node_has_export_button_no_path_param(qapp):
    definition = definition_by_kind("png_export")
    assert definition.kind == "png_export"
    assert [p.name for p in definition.params] == []  # 路径参数已移除
    node = node_class_by_kind("png_export")()
    assert node.panel.export_button.isVisible() is True
    assert node.panel._scrub_frames is False


def test_png_export_execute_writes_preview_frames_cache(tmp_path):
    artifact = make_sequence_artifact(tmp_path, 4)
    backend = MediaBackend(tmp_path / "workspace")
    result = node_class_by_kind("png_export").execute(
        [artifact], {}, backend.for_node("png")
    )
    assert len(result) == 4
    cache_dir = backend.for_node("png").workspace / "preview_frames"
    assert cache_dir.is_dir()
    written = sorted(cache_dir.glob("frame_*.png"))
    assert len(written) == 4
    # 再次运行原地覆盖固定缓存（不报错、帧数更新）。
    artifact2 = make_sequence_artifact(tmp_path, 2)
    node_class_by_kind("png_export").execute([artifact2], {}, backend.for_node("png"))
    assert len(list(cache_dir.glob("frame_*.png"))) == 2


def test_export_png_copies_frames_with_prefix(qapp, tmp_path, monkeypatch):
    """导出按钮：弹保存框（默认前缀 sequence_）→ 缓存帧复制为 sequence_0001.png…"""
    window = make_window(tmp_path)
    try:
        node = window.graph.create_node("anime_gif.PngExportNode")
        assert node.id in window.panels
        # 模拟已运行：往节点缓存写入 preview_frames/。
        artifact = make_sequence_artifact(tmp_path, 3)
        window.backend.for_node(node.id).export_pngs(artifact, window.backend.for_node(node.id).workspace / "preview_frames")
        node.dirty = False

        target = tmp_path / "out" / f"{PNG_EXPORT_DEFAULT_PREFIX}.png"
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *args, **kwargs: (str(target), "PNG (*.png)")),
        )
        window.export_png(node)

        out_dir = tmp_path / "out"
        assert sorted(p.name for p in out_dir.glob("*.png")) == [
            "sequence_0001.png",
            "sequence_0002.png",
            "sequence_0003.png",
        ]
        assert window.statusBar().currentMessage().startswith("已导出 3 个 PNG")
    finally:
        window.worker.shutdown()


def test_export_png_without_run_prompts_first(qapp, tmp_path, monkeypatch):
    """未运行（节点仍为脏）时导出：提示先运行，不写文件。"""
    window = make_window(tmp_path)
    try:
        node = window.graph.create_node("anime_gif.PngExportNode")
        assert node.dirty is True  # 尚未运行
        messages = []
        monkeypatch.setattr(
            QtWidgets.QMessageBox,
            "information",
            staticmethod(lambda *args, **kwargs: messages.append(args) or QtWidgets.QMessageBox.StandardButton.Ok),
        )
        monkeypatch.setattr(
            QtWidgets.QFileDialog,
            "getSaveFileName",
            staticmethod(lambda *args, **kwargs: (str(tmp_path / "out" / "sequence_.png"), "PNG (*.png)")),
        )
        window.export_png(node)
        assert messages, "应提示先运行节点"
        assert not (tmp_path / "out").exists()
    finally:
        window.worker.shutdown()


def test_export_node_dispatches_by_kind(qapp, tmp_path, monkeypatch):
    """导出按钮统一出口按节点类型分发：gif 合成 → export_gif，PNG 输出 → export_png。"""
    window = make_window(tmp_path)
    try:
        png_node = window.graph.create_node("anime_gif.PngExportNode")
        gif_node = window.graph.create_node("anime_gif.GifExportNode")
        calls = []
        monkeypatch.setattr(window, "export_png", lambda node: calls.append(("png", node)))
        monkeypatch.setattr(window, "export_gif", lambda node: calls.append(("gif", node)))
        window.export_node(png_node)
        window.export_node(gif_node)
        assert calls == [("png", png_node), ("gif", gif_node)]
    finally:
        window.worker.shutdown()
