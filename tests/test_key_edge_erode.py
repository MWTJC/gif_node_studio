"""超级键 / 颜色键「边缘腐蚀 px」语义测试（ADR-0154）。

背景：抠像只改 Alpha、RGB 保持原值；抗锯齿/压缩混色像素的颜色距离可能略大于
键出阈值而被保留下来。GIF 只有 1-bit 透明，这些残边在最终 GIF 里就是可见的
背景色描边。边缘腐蚀把前景 Alpha 掩码向内收缩 N 像素（方形结构元取邻域最小），
把这些残边一并清掉。

测试图 7×7（背景纯白，键出色 #ffffff，硬边）：
  - 5×5 外环 = 混色残边 (255,150,150)：距白色 ≈ 0.336 > 0.25，硬边不键出；
  - 中心 3×3 = 前景纯红 (255,0,0)：距白色 ≈ 0.816，保留；
  - 其余 = 纯白背景：完全键出。
腐蚀 1 px：5×5 区域缩成 3×3（外环残边全部透明，红块保留）；
腐蚀 2 px：只剩中心 1 px；腐蚀 3 px：全透明。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.process_nodes import ColorKeyNode, SuperKeyNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

WHITE = (255, 255, 255, 255)
FRINGE = (255, 150, 150, 255)
RED = (255, 0, 0, 255)

pytestmark = pytest.mark.decision("154")


def _make_artifact(tmp_path) -> SequenceArtifact:
    frame = tmp_path / "frame.png"
    pixels = [WHITE] * 49
    for y in range(1, 6):
        for x in range(1, 6):
            inside = 2 <= x <= 4 and 2 <= y <= 4
            pixels[y * 7 + x] = RED if inside else FRINGE
    image = Image.new("RGBA", (7, 7))
    image.putdata(pixels)
    image.save(frame)
    return SequenceArtifact((str(frame),), 7, 7, True, str(tmp_path / "cache"))


def _pixels(image_path: str) -> tuple[tuple[int, ...], ...]:
    with Image.open(image_path) as image:
        return tuple(image.convert("RGBA").getdata())


def _super_keyed(tmp_path, edge_erode: int):
    return MediaBackend(tmp_path).color_key_sequence(
        _make_artifact(tmp_path), key_color=(255, 255, 255), edge_strength=0.0,
        edge_erode=edge_erode,
    )


def _color_keyed(tmp_path, edge_erode: int):
    return MediaBackend(tmp_path).color_key_tolerance_sequence(
        _make_artifact(tmp_path), key_color=(255, 255, 255), tolerance=50.0, feather=0.0,
        edge_erode=edge_erode,
    )


def test_super_key_default_keeps_fringe(tmp_path):
    """默认不腐蚀（0）：硬边键出背景但保留混色残边 —— 旧行为不变。"""
    pixels = _pixels(_super_keyed(tmp_path, 0).frames[0])
    assert pixels[0][3] == 0            # 白色背景键出
    assert pixels[1 * 7 + 3][3] == 255  # 残边（距离 > 0.25）保留
    assert pixels[3 * 7 + 3][3] == 255  # 红色前景保留


@pytest.mark.parametrize("keyer", [_super_keyed, _color_keyed])
def test_erode_one_removes_fringe_keeps_foreground(tmp_path, keyer):
    """腐蚀 1 px：外环残边全部透明，红块 3×3 保留，RGB 保持原值。"""
    pixels = _pixels(keyer(tmp_path, 1).frames[0])
    assert pixels[1 * 7 + 3][3] == 0    # 残边被腐蚀掉
    for y in range(2, 5):
        for x in range(2, 5):
            assert pixels[y * 7 + x][3] == 255
            assert pixels[y * 7 + x][:3] == (255, 0, 0)
    # RGB 不改写（只改 Alpha）
    assert pixels[1 * 7 + 3][:3] == (255, 150, 150)


@pytest.mark.parametrize("keyer", [_super_keyed, _color_keyed])
def test_erode_shrink_amount_and_full_removal(tmp_path, keyer):
    """腐蚀 2 px 只剩中心 1 px；腐蚀 3 px 整块前景消失（全透明）。"""
    pixels = _pixels(keyer(tmp_path, 2).frames[0])
    opaque = [index for index, pixel in enumerate(pixels) if pixel[3] > 0]
    assert opaque == [3 * 7 + 3]

    pixels = _pixels(keyer(tmp_path, 3).frames[0])
    assert all(pixel[3] == 0 for pixel in pixels)


@pytest.mark.parametrize("keyer", [_super_keyed, _color_keyed])
def test_erode_only_decreases_alpha(tmp_path, keyer):
    """只减不增：每个像素腐蚀后的 Alpha ≤ 腐蚀前。"""
    before = _pixels(keyer(tmp_path, 0).frames[0])
    after = _pixels(keyer(tmp_path, 1).frames[0])
    assert all(new[3] <= old[3] for old, new in zip(before, after))


@pytest.mark.parametrize("call", ["super", "color"])
@pytest.mark.parametrize("bad", [-1, 65])
def test_invalid_edge_erode_rejected(tmp_path, call, bad):
    """越界腐蚀像素抛清晰中文错误（0–64）。"""
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="边缘腐蚀"):
        if call == "super":
            backend.color_key_sequence(
                _make_artifact(tmp_path), key_color=(255, 255, 255), edge_strength=0.0,
                edge_erode=bad,
            )
        else:
            backend.color_key_tolerance_sequence(
                _make_artifact(tmp_path), key_color=(255, 255, 255), tolerance=50.0, feather=0.0,
                edge_erode=bad,
            )


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app


def test_super_key_node_definition_and_execute(qt_app, tmp_path):
    """节点声明默认值（edge_erode=0）与 execute 透传（腐蚀 1 个像素）。"""
    node = SuperKeyNode()
    assert node.params == {"key_color": "#00ff00", "edge_strength": 50.0, "edge_erode": 0}
    assert node_class_by_kind("super_key") is SuperKeyNode
    assert SuperKeyNode in NODE_CLASSES

    backend = MediaBackend(tmp_path)
    result = SuperKeyNode.execute(
        [_make_artifact(tmp_path)],
        {"key_color": "#ffffff", "edge_strength": 0.0, "edge_erode": 1},
        backend,
    )
    pixels = _pixels(result.frames[0])
    assert pixels[1 * 7 + 3][3] == 0
    assert pixels[3 * 7 + 3][3] == 255


def test_color_key_node_execute_edge_erode(qt_app, tmp_path):
    """颜色键 execute 透传 edge_erode。"""
    backend = MediaBackend(tmp_path)
    result = ColorKeyNode.execute(
        [_make_artifact(tmp_path)],
        {"key_color": "#ffffff", "tolerance": 50.0, "feather": 0.0, "edge_erode": 1},
        backend,
    )
    pixels = _pixels(result.frames[0])
    assert pixels[1 * 7 + 3][3] == 0
    assert pixels[3 * 7 + 3][3] == 255
