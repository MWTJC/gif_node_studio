"""GIF 合成(gifski) 节点/后端测试（ADR-0124）。

覆盖：
- `build_gifski_args` 纯函数：默认参数、gifski 设计特性映射（质量三轴/
  尺寸限制/速度档/循环/bounce/固定色/合成底色）、非法值校验；
- `configure_gifski` 探测：runtime 缺失 → available=False；本机已放置 →
  版本探测；
- 真实编码（runtime 存在时）：3 帧 PNG → gifski → GIF 帧数/尺寸正确；
- 节点级：注册表解析 + execute（真实编码）。

真实编码用例在 runtime/gifski/gifski.exe 缺失时跳过（与 gifsicle 同款
运行时约定，见 scripts/prepare_gifski_runtime.py）。
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media import gifski as gifski_mod
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.media.gifski import _runtime_dir, build_gifski_args, configure_gifski
from gif_node_studio.nodes.export_nodes import GifExportGifskiNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

pytestmark = pytest.mark.decision("124")


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    """configure_gifski 幂等缓存每测试重置，避免互相污染。"""
    monkeypatch.setattr(gifski_mod, "_RUNTIME_CACHE", None)


def _make_artifact(tmp_path, count: int = 3, size: int = 32) -> SequenceArtifact:
    frames = []
    for index in range(count):
        path = tmp_path / f"f_{index:03d}.png"
        Image.new("RGBA", (size, size), (index * 40, 60, 120, 255)).save(path)
        frames.append(str(path))
    return SequenceArtifact(tuple(frames), size, size, True, str(tmp_path / "cache"))


# ---- build_gifski_args（纯函数） ----

def _write_frames(tmp_path, indices, prefix="frame_") -> list[str]:
    """按给定序号创建零填充帧文件（顺序 = indices 顺序），返回路径列表。"""
    frames = []
    for index in indices:
        path = tmp_path / f"{prefix}{index:06d}.png"
        path.write_bytes(b"")
        frames.append(str(path))
    return frames


def test_args_defaults(tmp_path):
    """同目录零填充帧 → 单 glob + 默认排序（无 --no-sort），命令行恒定短。"""
    frames = _write_frames(tmp_path, [0, 1])
    args = build_gifski_args(frames, "out.gif")
    assert "--quiet" in args
    assert "--no-sort" not in args          # glob + gifski 默认排序（零填充 = 帧序）
    assert "--fps=12" in args
    assert "-Q90" in args
    assert "--motion-quality=90" in args
    assert "--lossy-quality=90" in args
    assert "--repeat=0" in args
    assert "--fast" not in args and "--extra" not in args
    assert "--bounce" not in args
    assert not any(a.startswith("--width") or a.startswith("--height") for a in args)
    assert args[-2:] == ["--output", "out.gif"]
    glob_arg = args[-3]
    assert glob_arg.endswith("frame_*.png")  # 单 glob 而非逐帧路径
    assert len(glob_arg) < 200               # 命令行长度与帧数无关


def test_args_command_line_constant_for_many_frames(tmp_path):
    """1024 帧同目录：单 glob，命令行总长恒定（ADR-0125 超限回归）。"""
    frames = _write_frames(tmp_path, range(1024))
    args = build_gifski_args(frames, "out.gif")
    total = sum(len(argument) for argument in args)
    assert total < 2000  # 旧实现显式列表 ≈ 122 KiB >> CreateProcess 32 KiB 上限
    assert args[-3].endswith("frame_*.png")


def test_args_cross_directory_fallback(tmp_path):
    """跨目录帧 → 回退显式列表 + --no-sort（保持给定顺序）。"""
    d1, d2 = tmp_path / "d1", tmp_path / "d2"
    d1.mkdir()
    d2.mkdir()
    frames = [str(d1 / "frame_000000.png"), str(d2 / "frame_000001.png")]
    for frame in frames:
        Path(frame).write_bytes(b"")
    args = build_gifski_args(frames, "out.gif")
    assert "--no-sort" in args
    assert frames[0] in args and frames[1] in args


def test_args_unsorted_frames_fallback(tmp_path):
    """帧序非字典序 → 回退显式列表 + --no-sort（显式顺序优先）。"""
    frames = _write_frames(tmp_path, [3, 0, 1])  # 创建顺序 3,0,1 = 非字典序
    args = build_gifski_args(frames, "out.gif")
    assert "--no-sort" in args
    assert all(frame in args for frame in frames)
    # 显式列表顺序 = 传入顺序（3, 0, 1），不依赖文件名排序
    position = [args.index(frame) for frame in frames]
    assert position == sorted(position)


def test_args_features():
    """gifski 设计特性映射：尺寸限制/速度档/循环/bounce/固定色/合成底色。"""
    args = build_gifski_args(
        ["a.png"], "out.gif", fps=15, width=320, height=240,
        fast_mode="extra", repeat=-1, bounce=True,
        fixed_color="#ff0000", matte="#00ff00",
    )
    assert "--width=320" in args and "--height=240" in args
    assert "--extra" in args and "--fast" not in args
    assert "--repeat=-1" in args
    assert "--bounce" in args
    assert "--fixed-color=ff0000" in args  # 去 # 的 RGBHEX
    assert "--matte=00ff00" in args


def test_args_fast_mode():
    args = build_gifski_args(["a.png"], "out.gif", fast_mode="fast")
    assert "--fast" in args and "--extra" not in args


def test_args_invalid_values():
    with pytest.raises(ValueError, match="quality"):
        build_gifski_args(["a.png"], "out.gif", quality=0)
    with pytest.raises(ValueError, match="motion_quality"):
        build_gifski_args(["a.png"], "out.gif", motion_quality=101)
    with pytest.raises(ValueError, match="lossy_quality"):
        build_gifski_args(["a.png"], "out.gif", lossy_quality=0)
    with pytest.raises(ValueError, match="速度档"):
        build_gifski_args(["a.png"], "out.gif", fast_mode="turbo")


# ---- configure_gifski（探测） ----

def test_configure_missing(tmp_path):
    runtime = configure_gifski([tmp_path])  # 空目录
    assert not runtime.available and runtime.exe is None


def test_configure_real_runtime(tmp_path):
    runtime = configure_gifski([_runtime_dir()])
    if runtime.exe is None:
        pytest.skip("runtime/gifski/gifski.exe 未放置（运行 scripts/prepare_gifski_runtime.py）")
    assert runtime.available
    assert runtime.version


# ---- 真实编码（runtime 存在时） ----

@pytest.fixture()
def gifski_runtime():
    runtime = configure_gifski()
    if not runtime.available:
        pytest.skip("runtime/gifski/gifski.exe 未放置（运行 scripts/prepare_gifski_runtime.py）")
    return runtime


def test_real_encode(tmp_path, gifski_runtime):
    artifact = _make_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    out = backend.export_gif_gifski(artifact, tmp_path / "out.gif", fps=10, quality=80)
    with Image.open(out) as image:
        assert image.n_frames == 3
        assert image.size == (32, 32)


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app


def test_gifski_node_registered(qt_app):
    """注册表按稳定 kind 解析 + 目录含该节点。"""
    assert node_class_by_kind("gif_export_gifski") is GifExportGifskiNode
    assert GifExportGifskiNode in NODE_CLASSES


def test_gifski_node_color_params_always_enabled(qt_app):
    """固定色/合成底色色块恒可点（无 enabled_when 置灰，ADR-0125）。

    颜色选择器曾因 enabled_when 依赖「启用」勾选而被置灰（点击无响应）；
    改为色块恒可用，「启用」勾选只控制是否传参。
    """
    node = GifExportGifskiNode()
    by_name = {parameter.name: parameter for parameter in node.definition.params}
    assert by_name["fixed_color"].enabled_when is None
    assert by_name["matte_color"].enabled_when is None


def test_gifski_node_execute(tmp_path, gifski_runtime):
    artifact = _make_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    params = {
        "fps": 12.0, "quality": 90, "motion_quality": 90, "lossy_quality": 90,
        "out_width": 0, "out_height": 0, "fast_mode": "标准", "repeat": 0,
        "bounce": False, "fixed_color_enabled": False, "fixed_color": "#000000",
        "matte_enabled": False, "matte_color": "#ffffff",
        "transparent_preview": False,
    }
    out = GifExportGifskiNode.execute([artifact], params, backend)
    path = Path(out.ports["格式化清单"].sources[0])
    assert path.is_file()
    assert out.metadata["文件大小"]
    with Image.open(path) as image:
        assert image.n_frames == 3
