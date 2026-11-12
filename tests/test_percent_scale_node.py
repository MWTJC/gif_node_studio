"""百分比缩放（scale_percent_sequence / PercentScaleNode）语义测试。

覆盖：
- 放大（200% 最近邻）：宽高 ×2，最近邻像素精确复制（色值一致）；
- 缩小（50% Lanczos）：宽高减半，Alpha 随 RGBA 整体重采样保留；
- 100% = 原尺寸（仍物化独立缓存，尺寸/内容不变）；
- 非法百分比（<1 / >1000）与非法缩放算法报清晰中文错误；
- 节点级：PercentScaleNode 注册/默认参数/execute（标签 → 机器键）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
# 百分比缩放随分类重划迁入画面处理（process_nodes，ADR-0132）。
from gif_node_studio.nodes.process_nodes import PercentScaleNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

RED = (255, 0, 0, 255)
GREEN = (0, 255, 0, 128)
BLUE = (0, 0, 255, 64)
YELLOW = (255, 255, 0, 255)

pytestmark = pytest.mark.decision("129")


def _make_artifact(tmp_path) -> SequenceArtifact:
    frame = tmp_path / "frame.png"
    image = Image.new("RGBA", (2, 2))
    image.putdata([RED, GREEN, BLUE, YELLOW])
    image.save(frame)
    return SequenceArtifact((str(frame),), 2, 2, True, str(tmp_path / "cache"))


def _scaled(tmp_path, percent, resample):
    backend = MediaBackend(tmp_path)
    return backend.scale_percent_sequence(_make_artifact(tmp_path), percent=percent, resample=resample)


def test_scale_up_200_nearest(tmp_path):
    """200% 最近邻：2×2 → 4×4，每像素精确复制为 2×2 块（色值一致）。"""
    result = _scaled(tmp_path, 200, "nearest")
    assert result.width == 4 and result.height == 4
    with Image.open(result.frames[0]) as image:
        pixels = tuple(image.convert("RGBA").getdata())
    # 左上角 2×2 应为红色块（最近邻精确复制含 alpha）。
    assert pixels[0] == RED and pixels[1] == RED
    assert pixels[4] == RED and pixels[5] == RED
    # 右下角为黄色块。
    assert pixels[14] == YELLOW and pixels[15] == YELLOW


def test_scale_down_50(tmp_path):
    """50% Lanczos：2×2 → 1×1，Alpha 保留（RGBA 整体重采样）。"""
    result = _scaled(tmp_path, 50, "lanczos")
    assert result.width == 1 and result.height == 1
    with Image.open(result.frames[0]) as image:
        pixel = image.convert("RGBA").getpixel((0, 0))
    assert pixel[3] > 0  # 混合后的像素仍带 alpha
    assert len(result.frames) == 1


def test_scale_100_keeps_size_and_pixels(tmp_path):
    """100% = 原尺寸（仍物化本节点缓存，尺寸与内容不变）。"""
    result = _scaled(tmp_path, 100, "nearest")
    assert result.width == 2 and result.height == 2
    with Image.open(result.frames[0]) as image:
        pixels = tuple(image.convert("RGBA").getdata())
    assert pixels == (RED, GREEN, BLUE, YELLOW)
    assert result.has_alpha is True


def test_scale_percent_invalid(tmp_path):
    """非法百分比报清晰中文错误（不静默钳制）。"""
    with pytest.raises(ValueError, match="缩放百分比必须在 1–1000"):
        _scaled(tmp_path, 0, "nearest")
    with pytest.raises(ValueError, match="缩放百分比必须在 1–1000"):
        _scaled(tmp_path, 1001, "nearest")


def test_scale_resample_invalid(tmp_path):
    with pytest.raises(ValueError, match="未知缩放算法"):
        _scaled(tmp_path, 50, "bogus")


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app


def test_percent_scale_node_definition(qt_app):
    """节点声明：kind/标题/参数默认/注册表解析。"""
    node = PercentScaleNode()
    assert node.definition.kind == "percent_scale"
    assert node.NODE_NAME == "百分比缩放"
    assert node.params == {"percent": 100, "resample": "Lanczos"}
    assert node_class_by_kind("percent_scale") is PercentScaleNode
    assert PercentScaleNode in NODE_CLASSES


def test_percent_scale_node_execute(tmp_path):
    """节点级 execute：百分比 + 缩放算法标签 → 机器键 → backend。"""
    backend = MediaBackend(tmp_path)
    result = PercentScaleNode.execute(
        [_make_artifact(tmp_path)],
        {"percent": 200, "resample": "最近邻"},
        backend,
    )
    assert result.width == 4 and result.height == 4
    with Image.open(result.frames[0]) as image:
        assert image.convert("RGBA").getpixel((0, 0)) == RED
