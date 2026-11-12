"""中值去斑（median_filter_sequence / MedianFilterNode）语义测试。

覆盖：
- 后端语义：合成「暗底 | 1 px 过冲 | 亮块」上，中值 3×3/5×5/7×7 把过冲
  55 → 0 级、有过冲边缘 100% → 0%；去斑（Despeckle）55 → 43 级（压得更轻）；
- **Alpha 逐像素原样保留**（摘出/回填掩码配方）；
- 产物约定：逐帧 PNG 命名、帧数/尺寸不变；
- 边界：**非法偶数窗口**（4）与超出范围的窗口（2/9）报清晰中文错误——这正是
  节点侧把窗口做成「3×3/5×5/7×7 下拉」而非 3–7 数值滑条的原因；
- 节点级：声明与 execute 的「标签 → 机器键/取值」映射。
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
from gif_node_studio.nodes.sequence_nodes import MedianFilterNode

DARK, BRIGHT, OVERSHOOT = 40, 200, 255

pytestmark = pytest.mark.decision("137")


def _halo_artifact(tmp_path) -> tuple[SequenceArtifact, np.ndarray]:
    array = np.full((48, 48, 4), DARK, dtype=np.uint8)
    array[:, 24:] = BRIGHT
    array[:, 24] = OVERSHOOT
    array[0, 0] = (10, 20, 30, 128)
    frame = tmp_path / "source.png"
    Image.fromarray(array, "RGBA").save(frame)
    artifact = SequenceArtifact((str(frame),), 48, 48, True, str(tmp_path / "cache"))
    return artifact, np.asarray(Image.open(frame).convert("RGBA"))


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


@pytest.mark.parametrize("size", [3, 5, 7])
def test_median_reduces_overshoot(tmp_path, size):
    """中值滤波各窗口档都把强边亮侧过冲压到 0 级。"""
    artifact, source = _halo_artifact(tmp_path)
    before = metrics.ringing(metrics.luma(source[:, :, :3]))
    assert before[0] == pytest.approx(55.0, abs=1.0)

    result = MediaBackend(tmp_path).median_filter_sequence(artifact, size=size, algorithm="median")

    after = metrics.ringing(metrics.luma(_read(result.frames[0])[:, :, :3]))
    assert after[0] < before[0]
    assert after[0] == pytest.approx(0.0, abs=1.0)
    assert after[1] == 0.0
    assert result.frames[0].endswith("frame_000000.png")
    assert (result.width, result.height) == (48, 48)
    assert result.has_alpha is True


def test_despeckle_reduces_overshoot_and_keeps_alpha(tmp_path):
    """去斑档压过冲更轻（55 → 43），Alpha 仍逐像素不变。"""
    artifact, source = _halo_artifact(tmp_path)
    result = MediaBackend(tmp_path).median_filter_sequence(
        artifact, size=3, algorithm="despeckle"
    )
    after = _read(result.frames[0])
    after_ringing = metrics.ringing(metrics.luma(after[:, :, :3]))
    assert after_ringing[0] < 55.0
    assert np.array_equal(after[..., 3], source[..., 3])


def test_median_filter_rejects_bad_args(tmp_path):
    """非法窗口（偶数 4 / 超范围 2、9）与未知算法 → 清晰中文错误。"""
    artifact, _source = _halo_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    for bad_size in (4, 2, 9):
        with pytest.raises(ValueError, match="窗口大小必须是 3、5、7"):
            backend.median_filter_sequence(artifact, size=bad_size)
    with pytest.raises(ValueError, match="未知算法"):
        backend.median_filter_sequence(artifact, size=3, algorithm="bogus")


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_median_filter_node_definition(qt_app):
    """节点声明：kind / 标题 / 默认参数 / 注册表解析。"""
    node = MedianFilterNode()
    assert node.definition.kind == "median_filter"
    assert node.NODE_NAME == "中值去斑"
    assert node.params == {"algorithm": "中值滤波", "size": "3×3"}
    assert node.definition.panel.scrub_frames is True
    assert node_class_by_kind("median_filter") is MedianFilterNode
    assert MedianFilterNode in NODE_CLASSES


def test_median_filter_node_execute_maps_params(tmp_path):
    """节点级 execute：算法标签 → 机器键、窗口标签 → 整数取值。"""
    calls: list[tuple] = []

    class _FakeBackend:
        def median_filter_sequence(self, artifact, **kwargs):
            calls.append((artifact, kwargs))
            return "RESULT"

    artifact, _source = _halo_artifact(tmp_path)
    result = MedianFilterNode.execute(
        [artifact], {"algorithm": "去斑(Despeckle)", "size": "5×5"}, _FakeBackend()
    )
    assert result == "RESULT"
    passed, kwargs = calls[0]
    assert passed is artifact
    assert kwargs == {"size": 5, "algorithm": "despeckle"}
