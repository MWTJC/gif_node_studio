"""「输出到路径」节点（path_export）语义测试（ADR-0189）。

覆盖：
- 定义/注册：kind/标题/端口（格式化清单 MANIFEST + 序列图片 SEQUENCE，二选一）/参数；
- SEQUENCE → 目录模式：自动新建目录、清理旧 frame_*.png、frame_{index:06d}.png 命名；
- MANIFEST 成品清单（gif/webp/apng）→ 单文件复制：扩展名必须与源格式匹配；
- ICO 尺寸帧清单（STATIC_SEQUENCE）→ .ico 打包（write_ico）；
- 错误路径：空路径 / 无输入 / 双输入 / 序列给单文件扩展名 / 扩展名不匹配 /
  非成品清单不支持单文件输出。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest

from PIL import Image

from gif_node_studio.core.domain import MediaKind, MediaManifest
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

pytestmark = pytest.mark.decision("189")


@pytest.fixture(autouse=True)
def _qt_app(qt_app):
    """节点定义实例化（qtawesome 图标）需要离屏 QApplication。"""
    return qt_app


def _backend(tmp_path) -> MediaBackend:
    workspace = tmp_path / "cache"
    workspace.mkdir(parents=True, exist_ok=True)
    return MediaBackend(workspace)


def _blank(backend, frames: int = 2, width: int = 12, height: int = 8):
    return backend.blank_sequence(width=width, height=height, frames=frames, color="#ffffff")


def _exec(backend, inputs, output_path: str):
    node_class = node_class_by_kind("path_export")
    params = dict(node_class().definition.default_params())
    params["output_path"] = output_path
    return node_class.execute(inputs, params, backend)


def _make_gif(path: Path) -> Path:
    frames = [Image.new("RGBA", (6, 4), (index * 60, 0, 0, 255)) for index in range(2)]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=100, loop=0)
    return path


def test_definition_ports_params_and_registration(qt_app):
    node_class = node_class_by_kind("path_export")
    definition = node_class().definition
    assert definition.title == "输出到路径"
    assert definition.kind == "path_export"
    assert [(port.name, port.type.value) for port in definition.inputs] == [
        ("格式化清单", "manifest"),
        ("序列图片", "sequence"),
    ]
    assert definition.outputs == ()
    assert [parameter.name for parameter in definition.params] == ["output_path"]
    assert definition.default_params()["output_path"] == ""
    assert node_class in NODE_CLASSES
    assert node_class.METADATA_SPEC.labels == ("输出文件数", "输出总大小")
    # 无预览：CLI 不看预览，GUI 预览由上游合成节点完成（ADR-0192）
    assert definition.panel.no_preview is True
    assert definition.panel.scrub_frames is False


def test_sequence_writes_directory_and_creates_it(tmp_path):
    backend = _backend(tmp_path)
    artifact = _blank(backend, frames=2)
    target = tmp_path / "out" / "nested" / "seq"
    assert not target.exists()
    result = _exec(backend, [artifact], str(target))
    assert target.is_dir()
    names = sorted(path.name for path in result)
    assert names == ["frame_000000.png", "frame_000001.png"]
    for path in result:
        assert Path(path).is_file() and Path(path).parent == target


def test_sequence_cleans_stale_frames(tmp_path):
    backend = _backend(tmp_path)
    target = tmp_path / "seq"
    target.mkdir()
    stale = target / "frame_000099.png"
    Image.new("RGBA", (4, 4)).save(stale)
    other = target / "keep.txt"
    other.write_text("x", encoding="utf-8")
    result = _exec(backend, [_blank(backend, frames=1)], str(target))
    assert len(result) == 1
    assert not stale.exists()
    assert other.exists(), "只清理 frame_*.png，不动其它文件"


def test_manifest_gif_copies_single_file(tmp_path):
    backend = _backend(tmp_path)
    gif = _make_gif(tmp_path / "source.gif")
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    target = tmp_path / "out" / "deep" / "result.gif"
    result = _exec(backend, [manifest], str(target))
    assert result == target and target.is_file()
    assert target.read_bytes() == gif.read_bytes()


def test_manifest_webp_and_apng_copy_single_file(tmp_path):
    backend = _backend(tmp_path)
    frames = [Image.new("RGBA", (6, 4), (0, index * 50, 0, 255)) for index in range(2)]
    for fmt, suffix in (("WEBP", ".webp"), ("PNG", ".apng")):
        source = tmp_path / f"source{suffix}"
        frames[0].save(source, format=fmt, save_all=True, append_images=frames[1:], duration=100, loop=0)
        manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(source),))
        target = tmp_path / f"out{suffix}"
        result = _exec(backend, [manifest], str(target))
        assert result == target and target.is_file()
        assert target.read_bytes() == source.read_bytes()


def test_ico_frames_manifest_packed_to_ico(tmp_path):
    backend = _backend(tmp_path)
    big = tmp_path / "big.png"
    small = tmp_path / "small.png"
    Image.new("RGBA", (32, 32), (255, 0, 0, 255)).save(big)
    Image.new("RGBA", (16, 16), (0, 0, 255, 255)).save(small)
    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, (str(big), str(small)))
    target = tmp_path / "icon.ico"
    result = _exec(backend, [manifest], str(target))
    assert result == target and target.is_file()
    with Image.open(target) as image:
        assert set(image.info.get("sizes") or ()) == {(32, 32), (16, 16)}


def test_sequence_rejects_single_file_extension(tmp_path):
    backend = _backend(tmp_path)
    with pytest.raises(ValueError, match="只能输出到目录"):
        _exec(backend, [_blank(backend, frames=1)], str(tmp_path / "out.gif"))


def test_manifest_extension_mismatch_rejected(tmp_path):
    backend = _backend(tmp_path)
    gif = _make_gif(tmp_path / "source.gif")
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    with pytest.raises(ValueError, match="不匹配"):
        _exec(backend, [manifest], str(tmp_path / "result.webp"))


def test_non_finished_manifest_rejected(tmp_path):
    backend = _backend(tmp_path)
    frame = tmp_path / "frame.png"
    Image.new("RGBA", (8, 8)).save(frame)
    manifest = MediaManifest(MediaKind.STATIC_SEQUENCE, (str(frame),))
    with pytest.raises(ValueError, match="不支持单文件输出"):
        _exec(backend, [manifest], str(tmp_path / "result.png"))


@pytest.mark.decision("192")
def test_run_failed_marks_failing_node_error_status(make_window, monkeypatch):
    """链式中途节点失败：出错节点角标应为 error（而非停在 running）。

    回归点：`MainWindow._run_failed` 的 `break` 曾缩进在 `if` 外——首个已完成的
    干净祖先节点让循环提前退出，真正出错的尾节点停在 running 角标（工作状态）。
    """
    from PySide6 import QtWidgets

    window = make_window()
    window.graph.clear_session()
    blank = window.graph.create_node("anime_gif.BlankSequenceNode", name="空白序列")
    export = window.graph.create_node("anime_gif.PathExportNode", name="输出到路径")
    order = [blank, export]
    blank.dirty = False
    blank.set_status("clean")
    export.dirty = True
    export.set_status("running")
    monkeypatch.setattr(QtWidgets.QMessageBox, "critical", lambda *args, **kwargs: None)
    window.active_request = (export.id, order, export)
    window.active_revisions = {node.id: node.revision for node in order}

    window._run_failed(export.id, "输出到路径：请填写输出路径")

    assert export.view._status_state[0] == "error"
    assert blank.view._status_state[0] == "clean"
    assert window.active_request is None


def test_input_selection_and_path_errors(tmp_path):
    backend = _backend(tmp_path)
    artifact = _blank(backend, frames=1)
    gif = _make_gif(tmp_path / "source.gif")
    manifest = MediaManifest(MediaKind.ANIMATED_IMAGE, (str(gif),))
    with pytest.raises(ValueError, match="请填写输出路径"):
        _exec(backend, [artifact], "")
    with pytest.raises(ValueError, match="缺少输入"):
        _exec(backend, [], str(tmp_path / "out"))
    with pytest.raises(ValueError, match="只能连接一个输入"):
        _exec(backend, [manifest, artifact], str(tmp_path / "out"))
