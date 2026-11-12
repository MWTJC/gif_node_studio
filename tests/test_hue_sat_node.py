"""色相/饱和度（hue_sat_range_sequence / HueSaturationNode）语义测试。

ADR-0134：PS「色相/饱和度」选区/全图复刻，取代已删除的「色相调整」节点。

覆盖：
- 后端：全图色相旋转/去饱和/明度（±100 → 白/黑）、选区（红目标）只动目标
  色相带、带外颜色不动、Alpha 原样保留；
- 节点：kind/标题/参数默认/注册表解析（旧 kind "hue" 已不存在）、
  execute 把色域下拉 + 目标颜色解析为 center_hue（自定义 → hex 色相；
  预设 → 中心度数；全图 → None）；
- 旧存档迁移：anime_gif.HueNode 经 sanitize_session_data 自动改写为
  HueSaturationNode（amount → hue_delta，全图语义，零 unknown_types）。

测试图 2×2：
  (0,0) 纯红          —— 色相 0°（红色域中心）
  (1,0) 纯绿          —— 色相 120°
  (0,1) 半透明红 128  —— Alpha 保留检查
  (1,1) 灰 128        —— 无彩像素（饱和度 0）
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.process_nodes import HueSaturationNode
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind
from gif_node_studio.ui.session import sanitize_session_data

RED = (255, 0, 0, 255)
GREEN = (0, 255, 0, 255)
RED_SEMI = (255, 0, 0, 128)
GRAY = (128, 128, 128, 255)

pytestmark = pytest.mark.decision("134")


def _make_artifact(tmp_path) -> SequenceArtifact:
    frame = tmp_path / "frame.png"
    image = Image.new("RGBA", (2, 2))
    image.putdata([RED, GREEN, RED_SEMI, GRAY])
    image.save(frame)
    return SequenceArtifact((str(frame),), 2, 2, True, str(tmp_path / "cache"))


def _adjusted(tmp_path, **kwargs) -> tuple[tuple[int, ...], ...]:
    backend = MediaBackend(tmp_path)
    result = backend.hue_sat_range_sequence(_make_artifact(tmp_path), **kwargs)
    with Image.open(result.frames[0]) as image:
        return tuple(image.convert("RGBA").getdata())


def _near(actual: tuple[int, int, int], expected: tuple[int, int, int], tol: int = 2) -> bool:
    return all(abs(a - e) <= tol for a, e in zip(actual, expected))


# ---------------------------------------------------------------------------
# 后端：全图（PS Master）
# ---------------------------------------------------------------------------


def test_master_hue_shift(tmp_path):
    """全图色相旋转：红(0°) +60 → 黄(60°)，绿(120°) +60 → 青(180°)。"""
    pixels = _adjusted(tmp_path, center_hue=None, hue_delta=60.0)
    assert _near(pixels[0][:3], (255, 255, 0)), pixels[0]
    assert _near(pixels[1][:3], (0, 255, 255)), pixels[1]
    assert pixels[0][3] == 255 and pixels[3][3] == 255


def test_master_desaturate_to_gray(tmp_path):
    """全图饱和度 -100：彩色像素变灰（r==g==b），Alpha 原样。"""
    pixels = _adjusted(tmp_path, center_hue=None, sat_delta=-100.0)
    for index in (0, 1, 2):
        r, g, b, a = pixels[index]
        assert r == g == b, pixels[index]
    assert pixels[2][3] == 128  # 半透明红：Alpha 保留


def test_master_lightness_extremes(tmp_path):
    """全图明度 ±100：正 → 白，负 → 黑（PS 式向黑白混合）。"""
    pixels_white = _adjusted(tmp_path, center_hue=None, light_delta=100.0)
    assert all(pixels_white[i][:3] == (255, 255, 255) for i in range(4))
    pixels_black = _adjusted(tmp_path, center_hue=None, light_delta=-100.0)
    assert all(pixels_black[i][:3] == (0, 0, 0) for i in range(4))


# ---------------------------------------------------------------------------
# 后端：选区（目标色相带）
# ---------------------------------------------------------------------------


def test_range_only_affects_target_hue(tmp_path):
    """红色域（中心 0°，内 15°/外 45°）饱和度 -100：红去饱和，绿/灰不动。"""
    pixels = _adjusted(tmp_path, center_hue=0.0, sat_delta=-100.0)
    r, g, b, _ = pixels[0]
    assert r == g == b, pixels[0]  # 红 → 灰
    assert _near(pixels[1][:3], (0, 255, 0)), pixels[1]  # 绿 120° 带外不动
    assert pixels[2][:3] == pixels[0][:3]  # 半透明红同去饱和
    assert pixels[2][3] == 128


def test_range_hue_rotation_wraps_red_boundary(tmp_path):
    """红色域 -60°：红(0°) → 品红(300°)，绿不动；跨 0/360 环绕正确。"""
    pixels = _adjusted(tmp_path, center_hue=0.0, hue_delta=-60.0, feather_deg=0.0)
    assert _near(pixels[0][:3], (255, 0, 255)), pixels[0]  # 品红
    assert _near(pixels[1][:3], (0, 255, 0)), pixels[1]


def test_hard_edge_zero_feather(tmp_path):
    """过渡半宽 0 = 硬边：恰好落在范围外 30° 的像素完全不动。"""
    # 目标中心 60°（黄）内半宽 15 + 过渡 0：红 0°（距离 60）带外。
    pixels = _adjusted(tmp_path, center_hue=60.0, range_half=15.0, feather_deg=0.0,
                       sat_delta=-100.0)
    assert _near(pixels[0][:3], (255, 0, 0)), pixels[0]


# ---------------------------------------------------------------------------
# 节点声明与 execute
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app


def test_hue_sat_node_definition(qt_app):
    node = HueSaturationNode()
    assert node.definition.kind == "hue_sat"
    assert node.NODE_NAME == "色相/饱和度"
    assert node.params == {
        "target": "全图",
        "target_color": "#ff0000",
        "hue_delta": 0.0,
        "sat_delta": 0.0,
        "light_delta": 0.0,
        "range_half": 15.0,
        "feather": 30.0,
    }
    assert node_class_by_kind("hue_sat") is HueSaturationNode
    assert HueSaturationNode in NODE_CLASSES
    with pytest.raises(KeyError):
        node_class_by_kind("hue")  # 色相调整已删除（ADR-0134）


def test_execute_master_and_custom(qt_app, tmp_path):
    backend = MediaBackend(tmp_path)

    # 全图：target=全图 → center_hue=None（等价旧「色相调整」全图旋转）。
    result = HueSaturationNode.execute(
        [_make_artifact(tmp_path)],
        {"target": "全图", "target_color": "#ff0000", "hue_delta": 60.0,
         "sat_delta": 0.0, "light_delta": 0.0, "range_half": 15.0, "feather": 30.0},
        backend,
    )
    with Image.open(result.frames[0]) as image:
        pixels = tuple(image.convert("RGBA").getdata())
    assert _near(pixels[0][:3], (255, 255, 0))  # 红 → 黄
    assert _near(pixels[1][:3], (0, 255, 255))  # 绿 → 青

    # 自定义(取色器) #00ff00（绿 120°）+120°：绿 → 蓝(240°)，红不动。
    result = HueSaturationNode.execute(
        [_make_artifact(tmp_path)],
        {"target": "自定义(取色器)", "target_color": "#00ff00", "hue_delta": 120.0,
         "sat_delta": 0.0, "light_delta": 0.0, "range_half": 15.0, "feather": 30.0},
        backend,
    )
    with Image.open(result.frames[0]) as image:
        pixels = tuple(image.convert("RGBA").getdata())
    assert _near(pixels[1][:3], (0, 0, 255)), pixels[1]
    assert _near(pixels[0][:3], (255, 0, 0)), pixels[0]

    # 预设「红色」→ 中心 0°：红去饱和、绿不动。
    result = HueSaturationNode.execute(
        [_make_artifact(tmp_path)],
        {"target": "红色", "target_color": "#ff0000", "hue_delta": 0.0,
         "sat_delta": -100.0, "light_delta": 0.0, "range_half": 15.0, "feather": 30.0},
        backend,
    )
    with Image.open(result.frames[0]) as image:
        pixels = tuple(image.convert("RGBA").getdata())
    r, g, b, _ = pixels[0]
    assert r == g == b
    assert _near(pixels[1][:3], (0, 255, 0))


# ---------------------------------------------------------------------------
# 旧存档迁移：色相调整(hue) → 色相/饱和度(hue_sat)
# ---------------------------------------------------------------------------


def test_hue_archive_migrates_to_hue_sat(qt_app):
    class _Factory:
        nodes = {"anime_gif.HueSaturationNode": HueSaturationNode}

    data = {
        "nodes": {
            "hue_node": {
                "type_": "anime_gif.HueNode",
                "name": "色相调整",
                "custom": {"amount": 60.0, "node_parameters": {"amount": 60.0}},
            }
        },
        "connections": [],
    }
    report = sanitize_session_data(data, _Factory())

    node_data = data["nodes"]["hue_node"]
    assert node_data["type_"] == "anime_gif.HueSaturationNode"
    custom = node_data["custom"]
    assert custom["hue_delta"] == 60.0
    assert "amount" not in custom
    assert custom["node_parameters"]["hue_delta"] == 60.0
    assert "amount" not in custom["node_parameters"]
    # 迁移后按新节点定义清洗无任何调整报告（零丢失、无 unknown_types 噪音）。
    assert not report.has_adjustments()
    assert report.unknown_types == []
