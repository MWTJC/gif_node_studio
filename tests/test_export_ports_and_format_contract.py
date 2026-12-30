"""导出节点端口清理、成品文件清单与格式化分辨率唯一性契约（ADR-0187 / ADR-0188）。

覆盖：
- 输出节点端口声明：GIF×3 / WebP / APNG / ICO 合成 / GIF 优化只输出「格式化清单」
  （无 SEQUENCE 输出端口）；PNG 输出标题改名「序列输出」；
- manifest_format 集中格式探测（gif/webp/apng/ico/空）；
- WebP / APNG 导出输出成品文件清单（MediaKind.ANIMATED_IMAGE，指向固定缓存文件）；
- 成品动画清单可经格式化解码为图片序列（GIF/WebP/APNG 均按定义可解）；
- 格式化分辨率唯一性硬性要求：异尺寸静态序列清单拒绝并列出分辨率；
- GIF 专用消费者按 manifest_format 拒绝非 GIF（GIF 优化 / GIF 优化分析 / 逐帧色表 /
  调色板统计 / 伪影诊断）；
- 旧存档已删除输出端口连线迁移：透传节点改接上游（可链式）、ICO 合成剔除并记录报告。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest

from PIL import Image

from gif_node_studio.core.domain import MediaKind, MediaManifest, SequenceArtifact, manifest_format
from gif_node_studio.media import backend_analysis, backend_export
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

pytestmark = pytest.mark.decision("187", "188")


@pytest.fixture(autouse=True)
def _qt_app(qt_app):
    """节点定义实例化（qtawesome 图标）需要离屏 QApplication。"""
    return qt_app

EXPORT_KINDS = (
    "gif_export",
    "gif_export_ffmpeg",
    "gif_export_gifski",
    "gif_optimize",
    "ico_compose",
    "webp_export",
    "apng_export",
)


def _backend(tmp_path) -> MediaBackend:
    workspace = tmp_path / "cache"
    workspace.mkdir(parents=True, exist_ok=True)
    return MediaBackend(workspace)


def _blank(backend, frames: int = 2, width: int = 8, height: int = 6):
    return backend.blank_sequence(width=width, height=height, frames=frames, color="#ffffff")


def _params(kind: str) -> dict:
    return dict(node_class_by_kind(kind)().definition.default_params())


def _animated_file(tmp_path: Path, fmt: str, suffix: str) -> Path:
    frames = [Image.new("RGBA", (6, 4), (index * 60, 10, 20, 255)) for index in range(3)]
    path = tmp_path / f"source{suffix}"
    frames[0].save(path, format=fmt, save_all=True, append_images=frames[1:], duration=100, loop=0)
    return path


def test_export_nodes_declare_single_manifest_output(qt_app):
    for kind in EXPORT_KINDS:
        definition = node_class_by_kind(kind)().definition
        assert [port.name for port in definition.outputs] == ["格式化清单"], kind
        assert all(port.type.value == "manifest" for port in definition.outputs), kind
        assert all(port.type.value != "sequence" for port in definition.outputs), kind


def test_png_export_renamed_sequence_output(qt_app):
    definition = node_class_by_kind("png_export")().definition
    assert definition.title == "序列输出"
    assert definition.kind == "png_export"
    assert definition.panel.scrub_frames is True


def test_manifest_format_helper(tmp_path):
    for name, expected in (("a.gif", "gif"), ("a.WEBP", "webp"), ("a.apng", "apng"), ("a.ico", "ico"), ("a", "")):
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(tmp_path / name),))
        assert manifest_format(manifest) == expected


def test_webp_apng_export_emit_finished_manifest(tmp_path):
    backend = _backend(tmp_path)
    artifact = _blank(backend, frames=2)
    for kind, suffix in (("webp_export", ".webp"), ("apng_export", ".apng")):
        node_class = node_class_by_kind(kind)
        output = node_class.execute([artifact], _params(kind), backend.for_node(kind))
        assert set(output.ports) == {"格式化清单"}
        manifest = output.ports["格式化清单"]
        assert manifest.kind is MediaKind.ANIMATED_IMAGE
        assert manifest_format(manifest) == suffix.lstrip(".")
        assert Path(manifest.sources[0]).is_file()
        assert manifest.sources[0].endswith(suffix)


def test_finished_animated_manifests_decode_to_sequence(tmp_path):
    """成品动画清单按 SEQUENCE 定义可解：GIF / WebP / APNG 都能解码为等尺寸序列。"""
    backend = _backend(tmp_path)
    # 两帧颜色不同的图片序列（重复帧会被 WebP/APNG 写出器合并为单帧）。
    frame_paths = []
    for index, color in enumerate(((255, 0, 0, 255), (0, 255, 0, 255))):
        frame = tmp_path / f"frame_{index}.png"
        Image.new("RGBA", (8, 6), color).save(frame)
        frame_paths.append(str(frame))
    artifact = SequenceArtifact(tuple(frame_paths), 8, 6, True, str(tmp_path))
    webp = node_class_by_kind("webp_export").execute([artifact], _params("webp_export"), backend)
    apng = node_class_by_kind("apng_export").execute([artifact], _params("apng_export"), backend)
    gif_manifest = MediaManifest(
        MediaKind.ANIMATED_IMAGE, (str(_animated_file(tmp_path, "GIF", ".gif")),)
    )
    for manifest, expected_size in (
        (gif_manifest, (6, 4)),
        (webp.ports["格式化清单"], (8, 6)),
        (apng.ports["格式化清单"], (8, 6)),
    ):
        sequence = backend.format_manifest(manifest)
        assert len(sequence.frames) >= 2
        assert (sequence.width, sequence.height) == expected_size


def test_format_rejects_non_uniform_static_sequence(tmp_path):
    backend = _backend(tmp_path)
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    Image.new("RGBA", (10, 8)).save(first)
    Image.new("RGBA", (12, 8)).save(second)
    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, (str(first), str(second)))
    with pytest.raises(ValueError, match="分辨率唯一") as excinfo:
        backend.format_manifest(manifest)
    assert "10×8" in str(excinfo.value) and "12×8" in str(excinfo.value)


def test_format_accepts_uniform_static_sequence(tmp_path):
    backend = _backend(tmp_path)
    paths = []
    for index in range(2):
        path = tmp_path / f"f{index}.png"
        Image.new("RGBA", (10, 8), (index * 50, 0, 0, 255)).save(path)
        paths.append(str(path))
    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, tuple(paths))
    sequence = backend.format_manifest(manifest)
    assert len(sequence.frames) == 2
    assert (sequence.width, sequence.height) == (10, 8)


def test_ico_compose_declares_no_sequence_output(tmp_path):
    definition = node_class_by_kind("ico_compose")().definition
    assert [port.name for port in definition.outputs] == ["格式化清单"]
    assert definition.panel.scrub_frames is False
    backend = _backend(tmp_path)
    single = _blank(backend, frames=1, width=64, height=64)
    output = node_class_by_kind("ico_compose").execute([single], _params("ico_compose"), backend)
    manifest = output.ports["格式化清单"]
    assert manifest.kind is MediaKind.STATIC_SEQUENCE
    assert manifest.preview is not None
    with Image.open(manifest.preview) as preview:
        preview_size = preview.size
    assert preview_size == (64, 64), "预览应取最大尺寸帧"


def test_gif_only_consumers_reject_non_gif_manifest(tmp_path):
    webp = _animated_file(tmp_path, "WEBP", ".webp")
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(webp),))
    with pytest.raises(ValueError, match="GIF"):
        backend_export.optimize_gif(None, manifest, tmp_path / "out.gif")
    with pytest.raises(ValueError, match="GIF"):
        backend_analysis.analysis_gif_frames(tmp_path, None, None, manifest)
    with pytest.raises(ValueError, match="GIF"):
        backend_analysis.analysis_palette_frames(tmp_path, manifest)
    with pytest.raises(ValueError, match="GIF"):
        backend_analysis.analysis_palette(None, manifest)
    with pytest.raises(ValueError, match="GIF"):
        backend_analysis.artifact_metrics(tmp_path, None, None, manifest)


def test_session_migrates_removed_output_port_connections(qt_app):
    from NodeGraphQt import NodeGraph

    from gif_node_studio.ui.session import sanitize_session_data

    graph = NodeGraph()
    graph.register_nodes(NODE_CLASSES)
    data = {
        "nodes": {
            "blank": {"type_": "anime_gif.BlankSequenceNode", "name": "空白序列", "custom": {}},
            "gif1": {"type_": "anime_gif.GifExportNode", "name": "GIF 合成A", "custom": {}},
            "gif2": {"type_": "anime_gif.GifExportGifskiNode", "name": "GIF 合成B", "custom": {}},
            "gray": {"type_": "anime_gif.GrayscaleNode", "name": "灰度化", "custom": {}},
            "icon": {"type_": "anime_gif.IconComposeNode", "name": "ICO 合成", "custom": {}},
            "levels": {"type_": "anime_gif.LevelsNode", "name": "色阶", "custom": {}},
        },
        "connections": [
            {"out": ["blank", "序列图片"], "in": ["gif1", "序列图片"]},
            {"out": ["gif1", "序列图片"], "in": ["gif2", "序列图片"]},
            {"out": ["gif2", "序列图片"], "in": ["gray", "序列图片"]},
            {"out": ["icon", "序列图片"], "in": ["levels", "序列图片"]},
        ],
    }
    report = sanitize_session_data(data, graph.node_factory)
    assert data["connections"] == [
        {"out": ["blank", "序列图片"], "in": ["gif1", "序列图片"]},
        {"out": ["blank", "序列图片"], "in": ["gif2", "序列图片"]},
        {"out": ["blank", "序列图片"], "in": ["gray", "序列图片"]},
    ]
    assert len(report.remapped_connections) == 3
    assert any("ICO 合成" in message for message in report.remapped_connections)
    assert any("改接到上游" in message for message in report.remapped_connections)
    assert report.has_adjustments()
