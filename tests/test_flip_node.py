"""画面翻转（flip_sequence / FlipNode）语义测试。

覆盖：
- 水平翻转：左右镜像（A B / C D → B A / D C）；
- 垂直翻转：上下翻转（A B / C D → C D / A B）；
- Alpha 随像素正确翻转（几何变换逐像素搬运，不拆通道）；
- 输出尺寸/alpha 标志与原序列一致（翻转不改变画布）；
- 非法方向报清晰中文错误；
- 节点级：FlipNode 定义/注册/execute（标签 → 机器键 → backend.flip_sequence）。

测试图 2×2（每像素带不同 alpha）：
  (0,0) 不透明红 A        (1,0) 半透明绿 B (alpha=128)
  (0,1) 半透明蓝 C        (1,1) 不透明黄 D
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.process_nodes import FlipNode
from gif_node_studio.nodes.registry import node_class_by_kind

A = (255, 0, 0, 255)
B = (0, 255, 0, 128)
C = (0, 0, 255, 64)
D = (255, 255, 0, 255)

pytestmark = pytest.mark.decision("116")


def _make_artifact(tmp_path) -> SequenceArtifact:
    frame = tmp_path / "frame.png"
    image = Image.new("RGBA", (2, 2))
    image.putdata([A, B, C, D])
    image.save(frame)
    return SequenceArtifact((str(frame),), 2, 2, True, str(tmp_path / "cache"))


def _flipped(tmp_path, direction):
    backend = MediaBackend(tmp_path)
    result = backend.flip_sequence(_make_artifact(tmp_path), direction)
    with Image.open(result.frames[0]) as image:
        return tuple(image.convert("RGBA").getdata()), result


def test_flip_horizontal_mirrors(tmp_path):
    """水平翻转 = 左右镜像：A B / C D → B A / D C。"""
    pixels, _ = _flipped(tmp_path, "horizontal")
    assert pixels == (B, A, D, C)


def test_flip_vertical(tmp_path):
    """垂直翻转 = 上下翻转：A B / C D → C D / A B。"""
    pixels, _ = _flipped(tmp_path, "vertical")
    assert pixels == (C, D, A, B)


def test_flip_alpha_follows_pixel(tmp_path):
    """几何变换逐像素搬运：alpha 随像素移动，不丢不换。"""
    pixels_h, _ = _flipped(tmp_path, "horizontal")
    assert pixels_h[0] == B        # 半透明绿 B 移到左上
    assert pixels_h[0][3] == 128
    assert pixels_h[2] == D        # 不透明黄 D 移到左下
    assert pixels_h[2][3] == 255
    pixels_v, _ = _flipped(tmp_path, "vertical")
    assert pixels_v[2] == A        # 不透明红 A 移到左下
    assert pixels_v[2][3] == 255


def test_flip_output_metadata(tmp_path):
    """输出尺寸/alpha 标志与原序列一致（翻转不改变画布）。"""
    _, result = _flipped(tmp_path, "vertical")
    assert result.width == 2 and result.height == 2
    assert result.has_alpha is True
    assert len(result.frames) == 1


def test_flip_unknown_direction(tmp_path):
    """非法方向报清晰中文错误（不静默回退）。"""
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="未知翻转方向"):
        backend.flip_sequence(_make_artifact(tmp_path), "bogus")


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app


def test_flip_node_definition(qt_app):
    """节点声明：参数/默认值/注册 kind 解析。"""
    node = FlipNode()
    assert node.definition.kind == "flip"
    assert node.params == {"direction": "水平"}
    assert node.panel.values() == {"direction": "水平"}
    assert node_class_by_kind("flip") is FlipNode


def test_flip_node_execute(tmp_path):
    """节点级 execute：标签 → 机器键 → backend.flip_sequence 水平翻转。"""
    backend = MediaBackend(tmp_path)
    result = FlipNode.execute([_make_artifact(tmp_path)], {"direction": "水平"}, backend)
    with Image.open(result.frames[0]) as image:
        pixels = tuple(image.convert("RGBA").getdata())
    assert pixels == (B, A, D, C)
