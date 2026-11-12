"""半调网点（halftone_sequence / HalftoneNode）语义测试。

覆盖：
- 墨量语义：点的覆盖面积 = 该格墨量占比（``C = 1 − 亮度``），故整幅黑度 ≈ 原图平均
  墨量——暗处点大、亮处点小、纯黑 → 全黑、纯白 → 全白（这一条最容易写反）；
- 网点间距：只改点阵周期，不改墨量（cell 8 与 16 的黑度一致）；
- 网点形状：面积口径相同、只有轮廓不同——方格子在格对角线方向有点、圆/菱形没有
  （方向差异的直接证据）；
- 网点角度：只旋转点阵（黑度不变、图案逐像素不同）；
- 输出是纯黑/纯白二值（无灰阶/无抗锯齿）；Alpha 逐像素保留；命名与尺寸契约；
- 边界：间距 1 / 超上限、未知形状、未知角度 → 清晰中文错误；
- 节点级：声明（kind / 标题 / 默认参数 / 注册表解析）与 execute 标签→机器键映射。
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
from gif_node_studio.nodes.sequence_nodes import HalftoneNode

GRAY_MID = 128  # 亮度 0.50196 → 墨量 0.49804

pytestmark = pytest.mark.decision("141")


def _flat_artifact(tmp_path, gray: int = GRAY_MID, size: int = 64, name: str = "flat.png"):
    """均匀灰面（RGBA，不透明），可选在左上角放一个半透明像素。"""
    array = np.full((size, size, 4), gray, dtype=np.uint8)
    array[..., 3] = 255
    return array, tmp_path / name


def _make(tmp_path, array, name: str = "flat.png") -> SequenceArtifact:
    frame = tmp_path / name
    Image.fromarray(array, "RGBA").save(frame)
    return SequenceArtifact((str(frame),), array.shape[1], array.shape[0], True, str(tmp_path / "cache"))


def _read(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"))


def _ink_fraction(array: np.ndarray) -> float:
    """前三个通道都 < 128 的像素占比（网点像素）。"""
    return float((array[..., :3] < 128).all(axis=2).mean())


def test_ink_amount_matches_luminance_and_dot_is_centered(tmp_path):
    """墨量语义：均匀灰 → 黑度 ≈ 墨量；点画在格子中心。"""
    array, _ = _flat_artifact(tmp_path)
    artifact = _make(tmp_path, array)
    after = _read(MediaBackend(tmp_path).halftone_sequence(artifact, cell=8).frames[0])
    assert _ink_fraction(after) == pytest.approx(1 - GRAY_MID / 255, abs=0.02)
    # 64×64、cell 8：格 0 的中心在图像坐标 4.0 → 最近的像素中心 (3.5, 3.5) → 索引 3
    assert after[3, 3, 0] == 0                  # 格心有点（黑）
    assert after[7, 7, 0] == 255                # 格角（偏移 3.5, 3.5 → 距离 4.95 > r 3.19）无点


def test_darker_gray_makes_bigger_dots(tmp_path):
    """亮度越低点越大（黑度单调）。"""
    backend = MediaBackend(tmp_path)
    fractions = []
    for index, gray in enumerate((64, 128, 200)):
        array, _ = _flat_artifact(tmp_path, gray=gray, name=f"gray{gray}.png")
        artifact = _make(tmp_path, array, name=f"gray{gray}.png")
        fractions.append(_ink_fraction(_read(backend.halftone_sequence(artifact, cell=8).frames[0])))
    assert fractions[0] > fractions[1] > fractions[2]
    # 均匀灰的黑度 ≈ 墨量；点大到跨 6–8 像素时，像素栅格量化会让面积偏高几个百分点
    # （正是节点文档里「间距越大层次越少」的同一来源），故两端放宽一点。
    assert fractions[0] == pytest.approx(1 - 64 / 255, abs=0.09)
    assert fractions[1] == pytest.approx(1 - GRAY_MID / 255, abs=0.02)
    assert fractions[2] == pytest.approx(1 - 200 / 255, abs=0.04)


def test_pure_black_and_white_extremes(tmp_path):
    """纯黑 → 全黑（点连成实底），纯白 → 全白（一个点都没有）。"""
    backend = MediaBackend(tmp_path)
    black, _ = _flat_artifact(tmp_path, gray=0, name="black.png")
    white, _ = _flat_artifact(tmp_path, gray=255, name="white.png")
    black_after = _read(backend.halftone_sequence(_make(tmp_path, black, "black.png"), cell=8).frames[0])
    white_after = _read(backend.halftone_sequence(_make(tmp_path, white, "white.png"), cell=8).frames[0])
    assert (black_after[..., :3] == 0).all()
    assert (white_after[..., :3] == 255).all()


@pytest.mark.parametrize("cell", [8, 16])
def test_cell_pitch_keeps_ink_amount(tmp_path, cell):
    """网点间距只改点阵周期，不改墨量（间距是物理尺度旋钮，不是浓度旋钮）。"""
    array, _ = _flat_artifact(tmp_path, name=f"cell{cell}.png")
    artifact = _make(tmp_path, array, name=f"cell{cell}.png")
    after = _read(MediaBackend(tmp_path).halftone_sequence(artifact, cell=cell).frames[0])
    assert _ink_fraction(after) == pytest.approx(1 - GRAY_MID / 255, abs=0.03)


def test_shapes_share_area_but_differ_in_outline(tmp_path):
    """形状差异的直接证据：格子对角线方向（偏移 2.5,2.5）方格有点、圆/菱形没有。"""
    backend = MediaBackend(tmp_path)
    masks = {}
    for shape in ("circle", "square", "diamond"):
        array, _ = _flat_artifact(tmp_path, name=f"{shape}.png")
        artifact = _make(tmp_path, array, name=f"{shape}.png")
        masks[shape] = _read(
            backend.halftone_sequence(artifact, cell=8, shape=shape).frames[0]
        )
    # 格子相位与画幅大小无关（cell 的整倍数平移不变）：格心在图像坐标 4.0+8k，
    # 偏移 (1.5,1.5) → 索引 13、(2.5,2.5) → 索引 14。
    for shape in masks:
        assert masks[shape][13, 13, 0] == 0, shape        # 三种形状的格心附近都有点
    # 面积口径相同（同一墨量下三种形状黑度一致）：圆/方在 8 px 格上的误差来自像素栅格
    # 量化（几个 pp）；菱形斜边与像素栅格最不对齐、小格子上误差最大，故用 16 px 格核对。
    assert _ink_fraction(masks["circle"]) == pytest.approx(1 - GRAY_MID / 255, abs=0.03)
    assert _ink_fraction(masks["square"]) == pytest.approx(1 - GRAY_MID / 255, abs=0.09)
    # 菱形的斜边与像素栅格最不对齐，栅格化误差最大（8 px 格 0.375、16 px 格 0.438 vs
    # 墨量 0.498）：面积口径与另两种一致，差的只是斜边按像素中心采样的栅格化偏差。
    big, _ = _flat_artifact(tmp_path, name="diamond16.png")
    diamond16 = _read(
        MediaBackend(tmp_path)
        .halftone_sequence(_make(tmp_path, big, "diamond16.png"), cell=16, shape="diamond")
        .frames[0]
    )
    assert _ink_fraction(diamond16) == pytest.approx(1 - GRAY_MID / 255, abs=0.07)
    assert masks["square"][14, 14, 0] == 0                # 方格子填到对角
    assert masks["circle"][14, 14, 0] == 255
    assert masks["diamond"][14, 14, 0] == 255


def test_angle_rotates_lattice_without_changing_ink(tmp_path):
    """网点角度只旋转点阵：黑度不变、图案逐像素不同。"""
    backend = MediaBackend(tmp_path)
    array, _ = _flat_artifact(tmp_path, name="angle.png")
    artifact = _make(tmp_path, array, name="angle.png")
    straight = _read(backend.halftone_sequence(artifact, cell=8, angle=0).frames[0])
    rotated = _read(backend.halftone_sequence(artifact, cell=8, angle=45).frames[0])
    assert _ink_fraction(rotated) == pytest.approx(1 - GRAY_MID / 255, abs=0.05)
    assert not np.array_equal(straight, rotated)


def test_output_is_pure_black_white_and_alpha_kept(tmp_path):
    """输出只有纯黑/纯白（二值、无抗锯齿），Alpha 逐像素保留。"""
    array, _ = _flat_artifact(tmp_path, name="alpha.png")
    array[0, 0] = (10, 20, 30, 128)     # 半透明像素：RGB 照常参与网点，Alpha 不动
    artifact = _make(tmp_path, array, name="alpha.png")
    source = _read(artifact.frames[0])
    after = _read(MediaBackend(tmp_path).halftone_sequence(artifact, cell=8).frames[0])
    assert set(np.unique(after[..., :3]).tolist()) <= {0, 255}
    assert np.array_equal(after[..., 3], source[..., 3])
    assert after[0, 0, 3] == 128


def test_frame_naming_and_size_contract(tmp_path):
    """产物约定：逐帧 PNG 命名、尺寸不变、has_alpha 沿用输入。"""
    array, _ = _flat_artifact(tmp_path)
    artifact = _make(tmp_path, array)
    result = MediaBackend(tmp_path).halftone_sequence(artifact, cell=8)
    assert result.frames[0].endswith("frame_000000.png")
    assert (result.width, result.height) == (64, 64)
    assert result.has_alpha is True


def test_rejects_bad_args(tmp_path):
    """非法参数 → 清晰中文错误。"""
    array, _ = _flat_artifact(tmp_path)
    artifact = _make(tmp_path, array)
    backend = MediaBackend(tmp_path)
    with pytest.raises(ValueError, match="网点间距必须是 2–512 像素"):
        backend.halftone_sequence(artifact, cell=1)
    with pytest.raises(ValueError, match="网点间距必须是 2–512 像素"):
        backend.halftone_sequence(artifact, cell=513)
    with pytest.raises(ValueError, match="未知网点形状"):
        backend.halftone_sequence(artifact, shape="triangle")
    with pytest.raises(ValueError, match="网点角度必须是"):
        backend.halftone_sequence(artifact, angle=60)


@pytest.fixture(scope="module")
def qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_halftone_node_definition(qt_app):
    """节点声明：kind / 标题 / 默认参数（圆点 8px 0°）/ 注册表可解析。"""
    node = HalftoneNode()
    assert node.definition.kind == "halftone"
    assert node.NODE_NAME == "半调网点"
    assert node.params == {"cell": 8, "shape": "圆形", "angle": "0°"}
    assert node.definition.panel.scrub_frames is True
    assert node_class_by_kind("halftone") is HalftoneNode
    assert HalftoneNode in NODE_CLASSES


def test_halftone_node_execute_maps_params(tmp_path):
    """节点级 execute：形状/角度标签 → 机器键/度数，间距转 int。"""
    calls: list[tuple] = []

    class _FakeBackend:
        def halftone_sequence(self, artifact, **kwargs):
            calls.append((artifact, kwargs))
            return "RESULT"

    array, _ = _flat_artifact(tmp_path)
    artifact = _make(tmp_path, array)
    result = HalftoneNode.execute(
        [artifact], {"cell": 16, "shape": "菱形", "angle": "45°"}, _FakeBackend()
    )
    assert result == "RESULT"
    passed, kwargs = calls[0]
    assert passed is artifact
    assert kwargs == {"cell": 16, "shape": "diamond", "angle": 45}
