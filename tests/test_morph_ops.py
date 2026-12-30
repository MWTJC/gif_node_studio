"""形态学运算 9 项算法 / 结构元形状 / 旧存档兼容（ADR-0179）。

在 ADR-0138 的三档（open / close / lulu）+ Diamond 之上新增 6 项算法与 shape 下拉：
- erode / dilate：亮区变细 / 变粗（方向）；
- close_open：先闭后开（与 lulu 对偶——有可断言差异的合成图）；
- gradient（IM edge）/ tophat / bottom_hat：提取类（黑底蒙版）；
- shape：diamond / square / octagon（半径 1 时 octagon 与 diamond 同形，半径 2 才分道）；
- 全部 9 算法 × 3 形状 Alpha 逐像素不变；
- 节点声明 / 标签→机器键映射（旧三项标签逐字符保留）。
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

import numpy as np
from PIL import Image

from gif_node_studio.core.domain import SequenceArtifact
from gif_node_studio.core.options import MORPH_MODE, MORPH_SHAPE
from gif_node_studio.media.backend import MediaBackend
from gif_node_studio.nodes.sequence_nodes import MorphCleanNode

DARK, BRIGHT, OVERSHOOT = 40, 200, 255

pytestmark = pytest.mark.decision("179")


def _artifact(tmp_path, array: np.ndarray, name: str = "source.png") -> SequenceArtifact:
    frame = tmp_path / name
    Image.fromarray(array, "RGBA").save(frame)
    return SequenceArtifact((str(frame),), array.shape[1], array.shape[0], True, str(tmp_path / "cache"))


def _halo_array() -> np.ndarray:
    """暗底 40 | 1 px 亮线 255（第 24 列）| 亮块 200（第 30 列起）。"""
    array = np.full((48, 48, 4), DARK, dtype=np.uint8)
    array[..., 3] = 255
    array[:, 24, :3] = OVERSHOOT
    array[:, 30:, :3] = BRIGHT
    array[0, 0] = (10, 20, 30, 128)
    return array


def _notch_array() -> np.ndarray:
    """亮场 200 | 1 px 暗缺口 40（第 24 列）。"""
    array = np.full((48, 48, 4), BRIGHT, dtype=np.uint8)
    array[..., 3] = 255
    array[:, 24, :3] = DARK
    array[0, 0] = (10, 20, 30, 128)
    return array


def _dot_array() -> np.ndarray:
    """暗底 0 中央 1 px 亮点 255（测结构元形状）。"""
    array = np.zeros((21, 21, 4), dtype=np.uint8)
    array[..., 3] = 255
    array[10, 10, :3] = 255
    return array


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


def test_erode_shrinks_bright_and_dilate_grows_bright(tmp_path):
    halo = _halo_array()
    artifact = _artifact(tmp_path, halo, "halo.png")
    backend = MediaBackend(tmp_path)

    eroded = _read(backend.morphology_sequence(artifact, mode="erode", radius=1).frames[0])
    dilated = _read(backend.morphology_sequence(artifact, mode="dilate", radius=1).frames[0])

    # erode：1 px 亮线被吃掉；dilate：亮线加宽到 3 px（第 23..25 列）
    assert eroded[10, 24, 0] == DARK
    assert dilated[10, 23, 0] == OVERSHOOT and dilated[10, 24, 0] == OVERSHOOT and dilated[10, 25, 0] == OVERSHOOT
    assert dilated[10, 22, 0] == DARK

    notch = _notch_array()
    notch_artifact = _artifact(tmp_path, notch, "notch.png")
    eroded_n = _read(backend.morphology_sequence(notch_artifact, mode="erode", radius=1).frames[0])
    dilated_n = _read(backend.morphology_sequence(notch_artifact, mode="dilate", radius=1).frames[0])
    # erode：1 px 暗缺口加宽到 3 px；dilate：暗缺口被填平
    assert eroded_n[10, 23, 0] == DARK and eroded_n[10, 25, 0] == DARK
    assert dilated_n[10, 24, 0] == BRIGHT


def test_close_open_differs_from_lulu_order(tmp_path):
    """先闭后开 与 先开后闭 的顺序差异（对偶）：亮细线旁的小亮块后者被抹、前者保留。"""
    array = np.full((12, 12, 4), 100, dtype=np.uint8)
    array[..., 3] = 255
    array[:, 4, :3] = 255
    array[:, 8, :3] = 20
    array[2:5, 9:11, :3] = 200
    artifact = _artifact(tmp_path, array, "order.png")
    backend = MediaBackend(tmp_path)

    lulu = _read(backend.morphology_sequence(artifact, mode="lulu", radius=1).frames[0])
    close_open = _read(backend.morphology_sequence(artifact, mode="close_open", radius=1).frames[0])
    # 亮细线（第 4 列）两者都被抹掉；小亮块 (2,10) 只在先闭后开里保留
    assert lulu[10, 4, 0] == 100 and close_open[10, 4, 0] == 100
    assert lulu[2, 10, 0] == 100
    assert close_open[2, 10, 0] == 200


def test_extraction_modes_output_mask_on_black(tmp_path):
    """gradient / tophat / blackhat：提取类，平坦区为 0，特征处非 0（黑底蒙版）。"""
    halo = _halo_array()
    notch = _notch_array()
    halo_artifact = _artifact(tmp_path, halo, "halo.png")
    notch_artifact = _artifact(tmp_path, notch, "notch.png")
    backend = MediaBackend(tmp_path)

    gradient = _read(backend.morphology_sequence(halo_artifact, mode="gradient", radius=1).frames[0])
    assert gradient[10, 24, 0] == 215  # 255 − 40：亮线两侧的梯度
    assert gradient[10, 35, 0] == 0    # 亮块内部（远离边界）为 0

    tophat = _read(backend.morphology_sequence(halo_artifact, mode="tophat", radius=1).frames[0])
    assert tophat[10, 24, 0] == 215    # 被开运算抹掉的亮细线
    assert tophat[10, 35, 0] == 0 and tophat[10, 10, 0] == 0

    blackhat = _read(backend.morphology_sequence(notch_artifact, mode="blackhat", radius=1).frames[0])
    assert blackhat[10, 24, 0] == 160  # 200 − 40：被闭运算填掉的暗缺口
    assert blackhat[10, 35, 0] == 0


def test_shape_radius_semantics(tmp_path):
    """结构元形状：半径 1 菱形 5 px / 方形 9 px（对角像素）、八边形 = 菱形；半径 2 才分道。"""
    artifact = _artifact(tmp_path, _dot_array(), "dot.png")
    backend = MediaBackend(tmp_path)

    counts: dict[tuple[int, str], int] = {}
    diagonals: dict[tuple[int, str], int] = {}
    for radius in (1, 2):
        for shape in ("diamond", "square", "octagon"):
            image = _read(backend.morphology_sequence(artifact, mode="dilate", radius=radius, shape=shape).frames[0])
            counts[(radius, shape)] = int((image[..., 0] > 0).sum())
            diagonals[(radius, shape)] = int(image[10 + radius, 10 + radius, 0])

    assert counts[(1, "diamond")] == 5 and diagonals[(1, "diamond")] == 0
    assert counts[(1, "square")] == 9 and diagonals[(1, "square")] == 255
    assert counts[(1, "octagon")] == counts[(1, "diamond")]  # IM：半径 1 八边形与菱形同形
    assert counts[(2, "diamond")] == 13
    assert counts[(2, "square")] == 25
    assert counts[(2, "octagon")] == 21 and counts[(2, "octagon")] not in (
        counts[(2, "diamond")],
        counts[(2, "square")],
    )


def test_alpha_preserved_for_all_modes_and_shapes(tmp_path):
    artifact = _artifact(tmp_path, _halo_array())
    source = _halo_array()
    backend = MediaBackend(tmp_path)
    for mode in MORPH_MODE.key_set:
        for shape in MORPH_SHAPE.key_set:
            after = _read(backend.morphology_sequence(artifact, mode=mode, radius=1, shape=shape).frames[0])
            assert np.array_equal(after[..., 3], source[..., 3]), (mode, shape)


def test_morphology_rejects_bad_args(tmp_path):
    artifact = _artifact(tmp_path, _halo_array())
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="半径必须 ≥ 1"):
        backend.morphology_sequence(artifact, radius=0)
    with pytest.raises(ValueError, match="未知算法"):
        backend.morphology_sequence(artifact, mode="bogus")
    with pytest.raises(ValueError, match="未知结构元形状"):
        backend.morphology_sequence(artifact, shape="bogus")


def test_old_mode_labels_kept_and_new_modes_mapped(qt_app):
    """旧三项标签逐字符保留（旧存档值仍在选项内）；新 6 项标签→机器键有映射。"""
    assert MORPH_MODE.labels[:3] == ("先开后闭(LULU)", "仅开(去亮边)", "仅闭(去暗边)")
    assert MORPH_MODE.default == "先开后闭(LULU)"
    assert MORPH_MODE.key_of("仅腐蚀(亮区变细)") == "erode"
    assert MORPH_MODE.key_of("仅膨胀(亮区变粗)") == "dilate"
    assert MORPH_MODE.key_of("先闭后开(去暗点)") == "close_open"
    assert MORPH_MODE.key_of("形态学梯度(取轮廓)") == "gradient"
    assert MORPH_MODE.key_of("白顶帽(取亮细节)") == "tophat"
    assert MORPH_MODE.key_of("黑顶帽(取暗细节)") == "blackhat"
    assert MORPH_SHAPE.default == "菱形 Diamond"
    assert MORPH_SHAPE.key_of("方形 Square") == "square"

    node = MorphCleanNode()
    assert node.NODE_NAME == "形态学运算"
    assert node.params == {"mode": "先开后闭(LULU)", "shape": "菱形 Diamond", "radius": 1}
    assert node.definition.keywords  # 检索关键词已挂（ADR-0180）


def test_node_execute_maps_new_mode_and_shape(tmp_path):
    calls: list[dict] = []

    class _FakeBackend:
        def morphology_sequence(self, artifact, **kwargs):
            calls.append(kwargs)
            return "RESULT"

    artifact = _artifact(tmp_path, _halo_array())
    result = MorphCleanNode.execute(
        [artifact], {"mode": "白顶帽(取亮细节)", "shape": "方形 Square", "radius": 3}, _FakeBackend()
    )
    assert result == "RESULT"
    assert calls == [{"mode": "tophat", "radius": 3, "shape": "square"}]
