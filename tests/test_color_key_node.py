"""颜色键（color_key_tolerance_sequence / ColorKeyNode）语义测试。

「颜色键」与「超级键」的滤色逻辑区别（ADR-0129）：
- 超级键（color_key_sequence）：固定中心阈值 0.25 + 边缘处理强弱单滑条
  （过渡带围绕中心向两侧展开——羽化会渗透进中心，100% 时 0.25 附近的
  像素只半透明）；
- 颜色键：键控半径由用户**容差**决定（50% ≡ 0.25，0% 仅键出与背景色
  完全相同的像素），**羽化带自容差边界向外**延伸——容差内的像素完全
  透明，不被羽化削弱；同向键出、Alpha 只减不增、RGB 保持原值。

测试图 2×2：
  (0,0) 纯白          —— 背景（键出色 #ffffff）
  (1,0) 灰 204        —— 归一化距离恰 0.2（204/255 → 距离 51/255）
  (0,1) 纯红          —— 前景主体（距离 ≈0.816）
  (1,1) 半透明白 128  —— 原 alpha=128，键出后应降为 0（只减不增）
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.process_nodes import ColorKeyNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind

WHITE = (255, 255, 255, 255)
GRAY = (204, 204, 204, 255)   # 距离键出色 0.2（精确）
RED = (255, 0, 0, 255)
WHITE_SEMI = (255, 255, 255, 128)

pytestmark = pytest.mark.decision("129")


def _make_artifact(tmp_path) -> SequenceArtifact:
    frame = tmp_path / "frame.png"
    image = Image.new("RGBA", (2, 2))
    image.putdata([WHITE, GRAY, RED, WHITE_SEMI])
    image.save(frame)
    return SequenceArtifact((str(frame),), 2, 2, True, str(tmp_path / "cache"))


def _keyed(tmp_path, tolerance: float, feather: float) -> tuple[tuple[int, ...], ...]:
    backend = MediaBackend(tmp_path)
    result = backend.color_key_tolerance_sequence(
        _make_artifact(tmp_path), key_color=(255, 255, 255), tolerance=tolerance, feather=feather,
    )
    with Image.open(result.frames[0]) as image:
        return tuple(image.convert("RGBA").getdata())


def test_zero_tolerance_only_exact_color(tmp_path):
    """容差 0% + 羽化 0%：只键出与背景色完全相同的像素（白/半透明白）。"""
    pixels = _keyed(tmp_path, 0.0, 0.0)
    assert pixels[0][3] == 0    # 纯白：完全键出
    assert pixels[3][3] == 0    # 半透明白（RGB 相同）：完全键出
    assert pixels[1][3] == 255  # 灰（距离 0.2）：保留
    assert pixels[2][3] == 255  # 红：保留
    assert pixels[0][:3] == (255, 255, 255)  # RGB 保持原值


def test_tolerance_50_hard_edge(tmp_path):
    """容差 50% 硬边（中心 0.25）：距离 ≤ 0.25 全透明，灰 0.2 键出、红保留。"""
    pixels = _keyed(tmp_path, 50.0, 0.0)
    assert pixels[0][3] == 0
    assert pixels[1][3] == 0    # 灰 0.2 ≤ 0.25 → 键出
    assert pixels[3][3] == 0
    assert pixels[2][3] == 255


def test_tolerance_30_keeps_mid_gray_where_superkey_keys(tmp_path):
    """容差 30%（中心 0.15）硬边：灰 0.2 > 0.15 → 保留——超级键固定中心 0.25
    会把同像素键出（滤色逻辑差异的直接体现）。"""
    pixels = _keyed(tmp_path, 30.0, 0.0)
    assert pixels[1][3] == 255
    assert pixels[0][3] == 0
    # 对照：超级键（固定中心 0.25 + 硬边 0%）对同一灰像素键出。
    backend = MediaBackend(tmp_path)
    super_result = backend.color_key_sequence(_make_artifact(tmp_path), key_color=(255, 255, 255), edge_strength=0.0)
    with Image.open(super_result.frames[0]) as image:
        super_pixels = tuple(image.convert("RGBA").getdata())
    assert super_pixels[1][3] == 0


def test_feather_expands_outward_not_into_center(tmp_path):
    """羽化自容差边界向外延伸：容差内（纯白/半透明白）即使 100% 羽化仍完全透明；
    过渡带内（灰 0.2，中心 0.15 外 0.5 内）半透明；红（0.816 > 0.65）保留。
    —— 与超级键「过渡带围绕中心展开、羽化削弱中心附近」不同。"""
    pixels = _keyed(tmp_path, 30.0, 100.0)
    assert pixels[0][3] == 0
    assert pixels[3][3] == 0
    assert 0 < pixels[1][3] < 255  # 灰落在羽化带内 → 半透明
    assert pixels[2][3] == 255

    # 对照：超级键 100% 边缘处理（带围绕 0.25）把同样在 0.25 附近的灰变半透明，
    # 而颜色键容差 50% + 羽化 100% 把灰（≤ 容差中心 0.25）完全键出。
    backend = MediaBackend(tmp_path)
    super_result = backend.color_key_sequence(_make_artifact(tmp_path), key_color=(255, 255, 255), edge_strength=100.0)
    with Image.open(super_result.frames[0]) as image:
        super_pixels = tuple(image.convert("RGBA").getdata())
    assert 0 < super_pixels[1][3] < 255
    color_pixels = _keyed(tmp_path, 50.0, 100.0)
    assert color_pixels[1][3] == 0  # 灰 0.2 ≤ 中心 0.25 → 完全键出，不受羽化影响


def test_alpha_only_decreases(tmp_path):
    """只减不增：半透明白（原 alpha=128）键出后归零，不反弹。"""
    pixels = _keyed(tmp_path, 50.0, 0.0)
    assert pixels[3][3] == 0


def test_tolerance_100_bounds(tmp_path):
    """容差 100%（中心 0.5）仍不误伤对向色：红（距离 ≈0.816）保留。"""
    pixels = _keyed(tmp_path, 100.0, 0.0)
    assert pixels[0][3] == 0
    assert pixels[1][3] == 0
    assert pixels[2][3] == 255


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app


def test_color_key_node_definition(qt_app):
    """节点声明：kind/标题/参数默认/注册表解析。"""
    node = ColorKeyNode()
    assert node.definition.kind == "color_key"
    assert node.NODE_NAME == "颜色键"
    assert node.params == {"key_color": "#00ff00", "tolerance": 50.0, "feather": 50.0, "edge_erode": 0}
    assert node_class_by_kind("color_key") is ColorKeyNode
    assert ColorKeyNode in NODE_CLASSES


def test_color_key_node_execute(tmp_path):
    """节点级 execute：hex 键色解析 → backend.color_key_tolerance_sequence。"""
    backend = MediaBackend(tmp_path)
    result = ColorKeyNode.execute(
        [_make_artifact(tmp_path)],
        {"key_color": "#ffffff", "tolerance": 0.0, "feather": 0.0, "edge_erode": 0},
        backend,
    )
    with Image.open(result.frames[0]) as image:
        pixels = tuple(image.convert("RGBA").getdata())
    assert pixels[0][3] == 0
    assert pixels[1][3] == 255
    assert result.width == 2 and result.height == 2
