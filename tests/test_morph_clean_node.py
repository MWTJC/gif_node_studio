"""形态学清理（morphology_sequence / MorphCleanNode）语义测试。

覆盖：
- 方向语义（**本节点最容易用错的一处**）：
  * ``open`` / ``lulu``：把亮侧过冲（白边）压到 0 级；
  * ``close``：把**暗缺口填平**（亮场上 1 px 暗线被填成亮）——这正是它在源侧
    白边场景里「反向加重」的同一机制（膨胀亮侧过冲像素）；
- 两档产物都逐像素保留 Alpha（摘出/回填掩码配方）；
- 产物约定：逐帧 PNG 命名、帧数/尺寸不变；
- 边界：半径 0、未知方向报清晰中文错误；
- 节点级：声明与 execute 的「标签 → 机器键」映射。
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
from gif_node_studio.nodes.sequence_nodes import MorphCleanNode

DARK, BRIGHT, OVERSHOOT = 40, 200, 255

pytestmark = pytest.mark.decision("138")


def _artifact(tmp_path, array: np.ndarray, name: str = "source.png") -> tuple[SequenceArtifact, np.ndarray]:
    frame = tmp_path / name
    Image.fromarray(array, "RGBA").save(frame)
    artifact = SequenceArtifact((str(frame),), array.shape[1], array.shape[0], True, str(tmp_path / "cache"))
    return artifact, np.asarray(Image.open(frame).convert("RGBA"))


def _halo_artifact(tmp_path):
    """暗底 40 | 1 px 过冲 255 | 亮块 200。"""
    array = np.full((48, 48, 4), DARK, dtype=np.uint8)
    array[:, 24:] = BRIGHT
    array[:, 24] = OVERSHOOT
    array[0, 0] = (10, 20, 30, 128)
    return _artifact(tmp_path, array, "halo.png")


def _notch_artifact(tmp_path):
    """亮场 200 | 1 px 暗缺口 40（close 会填平它，open 不会）。"""
    array = np.full((48, 48, 4), BRIGHT, dtype=np.uint8)
    array[:, 24] = DARK
    array[0, 0] = (10, 20, 30, 128)
    return _artifact(tmp_path, array, "notch.png")


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


@pytest.mark.parametrize("mode", ["open", "lulu"])
def test_open_and_lulu_kill_bright_halo(tmp_path, mode):
    """仅开 / 先开后闭：强边亮侧过冲 55 → 0 级、有过冲边缘 → 0%。"""
    artifact, source = _halo_artifact(tmp_path)
    before = metrics.ringing(metrics.luma(source[:, :, :3]))
    assert before[0] == pytest.approx(55.0, abs=1.0)

    result = MediaBackend(tmp_path).morphology_sequence(artifact, mode=mode, radius=1)

    after = metrics.ringing(metrics.luma(_read(result.frames[0])[:, :, :3]))
    assert after[0] < before[0]
    assert after[0] == pytest.approx(0.0, abs=1.0)
    assert after[1] == 0.0
    assert result.frames[0].endswith("frame_000000.png")
    assert (result.width, result.height) == (48, 48)
    assert result.has_alpha is True


def test_close_fills_dark_notch_while_open_does_not(tmp_path):
    """方向差异的直接证据：close 填平 1 px 暗缺口，open 不动它。

    这就是「close 在源侧白边场景反向加重」的同一机制——膨胀亮侧细节。
    """
    artifact, _source = _notch_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    closed = _read(backend.morphology_sequence(artifact, mode="close", radius=1).frames[0])
    opened = _read(backend.morphology_sequence(artifact, mode="open", radius=1).frames[0])
    # 暗缺口（第 24 列）在 close 后被亮像素填平，open 后仍保持暗。
    assert closed[10, 24, 0] == BRIGHT
    assert opened[10, 24, 0] == DARK


def test_morphology_preserves_alpha_exactly(tmp_path):
    """两档产物都逐像素保留 Alpha（半透明像素不被结构元改写）。"""
    artifact, source = _halo_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    for mode in ("open", "close", "lulu"):
        after = _read(backend.morphology_sequence(artifact, mode=mode, radius=1).frames[0])
        assert np.array_equal(after[..., 3], source[..., 3]), mode


def test_morphology_rejects_bad_args(tmp_path):
    """半径 0 与未知方向 → 清晰中文错误。"""
    artifact, _source = _halo_artifact(tmp_path)
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="半径必须 ≥ 1"):
        backend.morphology_sequence(artifact, radius=0)
    with pytest.raises(ValueError, match="未知方向"):
        backend.morphology_sequence(artifact, mode="bogus")


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_morph_clean_node_definition(qt_app):
    """节点声明：kind / 标题 / 默认参数（**默认方向 = 先开后闭**）。"""
    node = MorphCleanNode()
    assert node.definition.kind == "morph_clean"
    assert node.NODE_NAME == "形态学清理"
    assert node.params == {"mode": "先开后闭(LULU)", "radius": 1}
    assert node.definition.panel.scrub_frames is True
    assert node_class_by_kind("morph_clean") is MorphCleanNode
    assert MorphCleanNode in NODE_CLASSES


def test_morph_clean_node_execute_maps_params(tmp_path):
    """节点级 execute：方向标签 → 机器键（仅开(去亮边) → open）。"""
    calls: list[tuple] = []

    class _FakeBackend:
        def morphology_sequence(self, artifact, **kwargs):
            calls.append((artifact, kwargs))
            return "RESULT"

    artifact, _source = _halo_artifact(tmp_path)
    result = MorphCleanNode.execute(
        [artifact], {"mode": "仅开(去亮边)", "radius": 2}, _FakeBackend()
    )
    assert result == "RESULT"
    passed, kwargs = calls[0]
    assert passed is artifact
    assert kwargs == {"mode": "open", "radius": 2}
