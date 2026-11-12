"""像素放大（pixel_upscale_sequence / PixelUpscaleNode）语义测试。

覆盖：
- 三种滤镜（libavfilter xbr / epx / scale=neighbor）× 各倍数：输出尺寸 =
  原尺寸 × 倍数，``SequenceArtifact`` 宽高随之更新；
- **最近邻是像素精确复制**（不产生任何新色：唯一色数不变、左上角像素逐位
  相同、每像素扩成 factor×factor 块）；xbr/epx 会插值出新色（唯一色数上升）
  ——两者行为差异即本节点「平滑放大 vs 像素风」的判据；
- Alpha 不参与插值：按整数倍块复制，半透明像素逐位保留；
- 边界：倍数 5、未知滤镜、**epx + 4×**（libavfilter 内部溢出）报清晰中文错误；
- 节点级：声明与 execute 的「标签 → 机器键/取值」映射。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import numpy as np
from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind
from gif_node_studio.nodes.sequence_nodes import PixelUpscaleNode

DARK, BRIGHT, OVERSHOOT = 40, 200, 255

pytestmark = pytest.mark.decision("139")


def _artifact(tmp_path) -> tuple[SequenceArtifact, np.ndarray]:
    """8×8：左半暗 40 / 右半亮 200，左上角半透明像素（共 4 种 RGBA 取值）。"""
    array = np.full((8, 8, 4), DARK, dtype=np.uint8)
    array[:, 4:] = BRIGHT
    array[0, 0] = (10, 20, 30, 128)
    frame = tmp_path / "source.png"
    Image.fromarray(array, "RGBA").save(frame)
    artifact = SequenceArtifact((str(frame),), 8, 8, True, str(tmp_path / "cache"))
    return artifact, np.asarray(Image.open(frame).convert("RGBA"))


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


@pytest.mark.parametrize("filter_name", ["xbr", "epx", "nearest"])
@pytest.mark.parametrize("factor", [2, 3])
def test_upscale_size_and_frame_contract(tmp_path, filter_name, factor):
    """三种滤镜 × 2×/3×：尺寸放大、帧名/帧数/has_alpha 契约保持。"""
    artifact, _source = _artifact(tmp_path)
    result = MediaBackend(tmp_path).pixel_upscale_sequence(
        artifact, factor=factor, filter=filter_name
    )
    assert (result.width, result.height) == (8 * factor, 8 * factor)
    assert result.frames[0].endswith("frame_000000.png")
    assert len(result.frames) == 1
    assert result.has_alpha is True
    assert _read(result.frames[0]).shape == (8 * factor, 8 * factor, 4)


@pytest.mark.parametrize("factor", [2, 3, 4])
def test_nearest_is_exact_pixel_replication(tmp_path, factor):
    """最近邻：唯一色数不变（零新色）、左上角像素逐位相同、每像素扩成 factor² 块。"""
    artifact, source = _artifact(tmp_path)
    before_colors = np.unique(source.reshape(-1, 4), axis=0).shape[0]

    result = MediaBackend(tmp_path).pixel_upscale_sequence(
        artifact, factor=factor, filter="nearest"
    )

    after = _read(result.frames[0])
    assert np.unique(after.reshape(-1, 4), axis=0).shape[0] == before_colors
    assert tuple(after[0, 0]) == tuple(source[0, 0])
    # 左上角 factor×factor 块全部等于源像素（整数倍块复制）。
    block = after[:factor, :factor].reshape(-1, 4)
    assert all(tuple(pixel) == tuple(source[0, 0]) for pixel in block)


def test_color_introduction_order_nearest_epx_xbr(tmp_path):
    """新色引入程度：最近邻 < epx < xbr（本合成素材实测 4 / 5 / 6 色）。

    真实素材同向（motion.gif 帧 0 唯一色：源 254 → xbr 2× **15837**（平滑插值
    造新色）、epx 3× **254**、最近邻 2×/**4× 254**（复用原色板））——像素放大
    滤镜对 GIF 下游调色板友好度就是这条排序，帮助文本与文档据此写。
    """
    artifact, source = _artifact(tmp_path)
    before_colors = np.unique(source.reshape(-1, 4), axis=0).shape[0]

    counts = {}
    for name in ("nearest", "epx", "xbr"):
        result = MediaBackend(tmp_path).pixel_upscale_sequence(
            artifact, factor=2, filter=name
        )
        counts[name] = np.unique(_read(result.frames[0]).reshape(-1, 4), axis=0).shape[0]

    assert counts["nearest"] == before_colors
    assert counts["nearest"] < counts["epx"] < counts["xbr"]


def test_alpha_is_block_copied_not_interpolated(tmp_path):
    """Alpha 不参与插值：半透明角像素逐位保留并成 factor×factor 块（xbr 亦然）。"""
    artifact, _source = _artifact(tmp_path)
    result = MediaBackend(tmp_path).pixel_upscale_sequence(
        artifact, factor=2, filter="xbr"
    )
    after = _read(result.frames[0])
    assert after[0, 0, 3] == 128
    assert after[1, 1, 3] == 128
    assert after[0, 1, 3] == 128 and after[1, 0, 3] == 128


def test_upscale_rejects_bad_args(tmp_path):
    """倍数 5 / 未知滤镜 / epx + 4× → 清晰中文错误（epx 由 libavfilter 限制）。"""
    artifact, _source = _artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="放大倍数必须是 2/3/4"):
        backend.pixel_upscale_sequence(artifact, factor=5)
    with pytest.raises(ValueError, match="未知放大滤镜"):
        backend.pixel_upscale_sequence(artifact, filter="bogus")
    with pytest.raises(ValueError, match="epx 滤镜只支持 2×/3×"):
        backend.pixel_upscale_sequence(artifact, factor=4, filter="epx")


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_pixel_upscale_node_definition(qt_app):
    """节点声明：kind / 标题 / 默认参数（2× + xbr）/ 注册表解析。"""
    node = PixelUpscaleNode()
    assert node.definition.kind == "pixel_upscale"
    assert node.NODE_NAME == "像素放大"
    assert node.params == {"factor": "2×", "filter": "xbr(平滑放大)"}
    assert node.definition.panel.scrub_frames is True
    assert node_class_by_kind("pixel_upscale") is PixelUpscaleNode
    assert PixelUpscaleNode in NODE_CLASSES


def test_pixel_upscale_node_execute_maps_params(tmp_path):
    """节点级 execute：倍数标签 → 整数、滤镜标签 → 机器键。"""
    calls: list[tuple] = []

    class _FakeBackend:
        def pixel_upscale_sequence(self, artifact, **kwargs):
            calls.append((artifact, kwargs))
            return "RESULT"

    artifact, _source = _artifact(tmp_path)
    result = PixelUpscaleNode.execute(
        [artifact], {"factor": "3×", "filter": "最近邻(整数倍)"}, _FakeBackend()
    )
    assert result == "RESULT"
    passed, kwargs = calls[0]
    assert passed is artifact
    assert kwargs == {"factor": 3, "filter": "nearest"}
