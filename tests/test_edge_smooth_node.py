"""保边平滑（edge_smooth_sequence / EdgeSmoothNode）语义测试。

覆盖：
- 后端语义：合成「暗底 | 1 px 过冲 | 亮块」素材上，kuwahara 把强边亮侧过冲
  实测 55 → 3 级、有过冲边缘 100% → 0%（口径 = media/artifact_metrics）；
- **Alpha 逐像素原样保留**（空间算子会连带滤波 alpha，靠摘出/回填掩码配方
  保住——本用例即该配方的回归护栏）；
- 产物约定：逐帧 PNG 命名 ``frame_000000.png``、帧数/尺寸不变；
- 边界：radius 0、未知算法报清晰中文错误；
- 节点级：声明（kind/标题/默认参数/注册表）与 execute 的「标签 → 机器键」映射。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import numpy as np
from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.media import artifact_metrics as metrics
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.registry import NODE_CLASSES, node_class_by_kind
from gif_node_studio.nodes.sequence_nodes import EdgeSmoothNode

DARK, BRIGHT, OVERSHOOT = 40, 200, 255
SEMI_TRANSPARENT = (10, 20, 30, 128)

pytestmark = pytest.mark.decision("136")


def _halo_artifact(tmp_path) -> tuple[SequenceArtifact, np.ndarray]:
    """48×48：暗底 40 | 1 px 过冲 255 | 亮块 200；左上角一个半透明像素。"""
    array = np.full((48, 48, 4), DARK, dtype=np.uint8)
    array[:, 24:] = BRIGHT
    array[:, 24] = OVERSHOOT
    array[0, 0] = SEMI_TRANSPARENT
    frame = tmp_path / "source.png"
    Image.fromarray(array, "RGBA").save(frame)
    artifact = SequenceArtifact((str(frame),), 48, 48, True, str(tmp_path / "cache"))
    return artifact, np.asarray(Image.open(frame).convert("RGBA"))


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


def test_edge_smooth_reduces_overshoot(tmp_path):
    """kuwahara 半径 2：过冲 55 → 3 级、有过冲边缘 100% → 0%，帧名/尺寸不变。"""
    artifact, source = _halo_artifact(tmp_path)
    before = metrics.ringing(metrics.luma(source[:, :, :3]))
    assert before[0] == pytest.approx(55.0, abs=1.0)

    result = MediaBackend(tmp_path).edge_smooth_sequence(artifact, radius=2, algorithm="kuwahara")

    after = metrics.ringing(metrics.luma(_read(result.frames[0])[:, :, :3]))
    assert after[0] < before[0]
    assert after[0] == pytest.approx(3.0, abs=1.0)
    assert after[1] == 0.0
    assert result.frames[0].endswith("frame_000000.png")
    assert (result.width, result.height) == (48, 48)
    assert len(result.frames) == 1
    assert result.has_alpha is True


def test_edge_smooth_preserves_alpha_exactly(tmp_path):
    """Alpha 逐像素不变（半透明像素 128 不被邻域运算改写），RGB 确实变了。"""
    artifact, source = _halo_artifact(tmp_path)
    result = MediaBackend(tmp_path).edge_smooth_sequence(artifact, radius=2, algorithm="kuwahara")
    after = _read(result.frames[0])
    assert np.array_equal(after[..., 3], source[..., 3])
    assert after[0, 0, 3] == 128
    assert not np.array_equal(after[..., :3], source[..., :3])


def test_edge_smooth_bilateral_keeps_frame_contract(tmp_path):
    """双边滤波（备选档）：产物合法、Alpha 保留；合成素材上它近乎不动画面

    （本类素材实测去噪极弱且成倍增加唯一色数——见 ADR-0136，故默认档是
    Kuwahara；这里只锁产物契约，不对效果做强断言）。
    """
    artifact, source = _halo_artifact(tmp_path)
    result = MediaBackend(tmp_path).edge_smooth_sequence(artifact, radius=2, algorithm="bilateral")
    after = _read(result.frames[0])
    assert np.array_equal(after[..., 3], source[..., 3])
    assert (result.width, result.height) == (48, 48)


def test_edge_smooth_rejects_bad_args(tmp_path):
    """radius 0 / 未知算法 → 清晰中文 ValueError。"""
    artifact, _source = _halo_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="半径必须 ≥ 1"):
        backend.edge_smooth_sequence(artifact, radius=0)
    with pytest.raises(ValueError, match="未知算法"):
        backend.edge_smooth_sequence(artifact, radius=2, algorithm="bogus")


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_edge_smooth_node_definition(qt_app):
    """节点声明：kind / 标题 / 默认参数 / 注册表解析（序列处理类）。"""
    node = EdgeSmoothNode()
    assert node.definition.kind == "edge_smooth"
    assert node.NODE_NAME == "保边平滑"
    assert node.params == {"algorithm": "Kuwahara", "radius": 2}
    assert node.definition.panel.scrub_frames is True
    assert node_class_by_kind("edge_smooth") is EdgeSmoothNode
    assert EdgeSmoothNode in NODE_CLASSES


def test_edge_smooth_node_execute_maps_params(tmp_path):
    """节点级 execute：标签 → 机器键传给后端（算法标签走 options 唯一源头）。"""
    calls: list[tuple] = []

    class _FakeBackend:
        def edge_smooth_sequence(self, artifact, **kwargs):
            calls.append((artifact, kwargs))
            return "RESULT"

    artifact, _source = _halo_artifact(tmp_path)
    result = EdgeSmoothNode.execute(
        [artifact], {"algorithm": "双边滤波", "radius": 4}, _FakeBackend()
    )
    assert result == "RESULT"
    passed, kwargs = calls[0]
    assert passed is artifact
    assert kwargs == {"radius": 4, "algorithm": "bilateral"}


def test_edge_smooth_node_execute_end_to_end(tmp_path):
    """节点级 execute 接真实后端：默认参数（Kuwahara / 半径 2）确实降过冲。"""
    artifact, source = _halo_artifact(tmp_path)
    before = metrics.ringing(metrics.luma(source[:, :, :3]))
    result = EdgeSmoothNode.execute(
        [artifact], {"algorithm": "Kuwahara", "radius": 2}, MediaBackend(tmp_path)
    )
    after = metrics.ringing(metrics.luma(_read(result.frames[0])[:, :, :3]))
    assert after[0] < before[0]
